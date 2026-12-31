import AppKit

let files = FileManager.default
let base = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let volume = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
let uuid = CommandLine.arguments[3].uppercased()
let current = base.appendingPathComponent("current").path
let local = base.appendingPathComponent("SSD").path
let external = volume.appendingPathComponent("Caches").path

let xcode = files.homeDirectoryForCurrentUser.appendingPathComponent("Library/Developer/Xcode").path
let retired = base.appendingPathComponent("retired").path
let worker = DispatchQueue(label: "local.cachedock.cleanup", qos: .utility)
var pending = Set<String>()
var connected = false
var retryCleanup = false

let directoryFlags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY | O_CLOEXEC

func systemError() -> POSIXError {
    POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
}

// Resolve child names relative to the opened directory throughout cleanup.
func emptyDirectory(_ fd: Int32, device: dev_t) throws {
    let copy = dup(fd)
    guard copy >= 0 else { throw systemError() }
    guard let stream = fdopendir(copy) else {
        let error = systemError()
        close(copy)
        throw error
    }
    defer { closedir(stream) }
    var failure: Error?
    while true {
        errno = 0
        guard let entry = readdir(stream) else {
            if errno != 0 { throw systemError() }
            break
        }
        do {
            try withUnsafeBytes(of: &entry.pointee.d_name) { bytes in
                let name = bytes.bindMemory(to: CChar.self).baseAddress!
                if strcmp(name, ".") == 0 || strcmp(name, "..") == 0 { return }
                var info = stat()
                if fstatat(fd, name, &info, AT_SYMLINK_NOFOLLOW) != 0 {
                    if errno == ENOENT { return }
                    throw systemError()
                }
                let folder = (info.st_mode & S_IFMT) == S_IFDIR
                if folder {
                    let child = openat(fd, name, directoryFlags)
                    guard child >= 0 else { throw systemError() }
                    defer { close(child) }
                    guard fstat(child, &info) == 0, info.st_dev == device else {
                        throw POSIXError(.EXDEV)
                    }
                    try emptyDirectory(child, device: device)
                }
                if unlinkat(fd, name, folder ? AT_REMOVEDIR : 0) != 0 && errno != ENOENT {
                    throw systemError()
                }
            }
        } catch { failure = error }
    }
    if let error = failure { throw error }
}

func discardRetired(_ fd: Int32) {
    retryCleanup = false
    worker.async {
        defer { close(fd) }
        do {
            var info = stat()
            guard fstat(fd, &info) == 0 else { throw systemError() }
            try emptyDirectory(fd, device: info.st_dev)
        } catch {
            NSLog("Cache cleanup: %@", String((error as NSError).code))
            DispatchQueue.main.async { retryCleanup = true }
        }
    }
}

func clearLocal(_ key: String, into trash: Int32) throws {
    let parent = open(key == "Xcode" ? xcode : local, directoryFlags)
    guard parent >= 0 else { throw systemError() }
    defer { close(parent) }
    let name = key == "Xcode" ? ".DerivedData-SSD" : key
    var info = stat()
    if fstatat(parent, name, &info, AT_SYMLINK_NOFOLLOW) == 0 {
        guard (info.st_mode & S_IFMT) == S_IFDIR else { throw POSIXError(.ENOTDIR) }
        if renameat(parent, name, trash, UUID().uuidString) != 0 { throw systemError() }
    } else if errno != ENOENT {
        throw systemError()
    }
    if mkdirat(parent, name, 0o700) != 0 { throw systemError() }
}

let defaults = ["npm", "pip", "go-build", "homebrew", "zig", "Xcode"]

let selection = Array(CommandLine.arguments.dropFirst(4))
let caches = selection.isEmpty ? defaults : defaults.filter(selection.contains)
let managesXcode = caches.contains("Xcode")

func destination(_ name: String) -> String {
    external + "/" + (name == "Xcode" ? "Xcode/DerivedData" : name)
}

func validDirectory(_ path: String, device: dev_t) -> Bool {
    var info = stat()
    return lstat(path, &info) == 0 && info.st_dev == device &&
        (info.st_mode & S_IFMT) == S_IFDIR
}

func canWrite(_ path: String, probe: Bool) -> Bool {
    if access(path, W_OK | X_OK) != 0 { return false }
    if !probe { return true }
    let file = path + "/.cachedock-" + UUID().uuidString
    let fd = open(file, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
    if fd < 0 { return false }
    defer { close(fd) }
    return unlink(file) == 0
}

func destinationsReady(probe: Bool) -> Bool {
    var disk = stat()
    guard lstat(volume.path, &disk) == 0, (disk.st_mode & S_IFMT) == S_IFDIR,
          validDirectory(external, device: disk.st_dev) else { return false }
    if managesXcode && !validDirectory(external + "/Xcode", device: disk.st_dev) { return false }
    return caches.allSatisfy { name in
        let path = destination(name)
        return validDirectory(path, device: disk.st_dev) && canWrite(path, probe: probe)
    }
}

func checkLink(_ path: String) throws {
    var info = stat()
    if lstat(path, &info) == 0 {
        guard (info.st_mode & S_IFMT) == S_IFLNK else { throw POSIXError(.EEXIST) }
        let target = try files.destinationOfSymbolicLink(atPath: path)
        let allowed = path == current ? [local, external] :
            [xcode + "/.DerivedData-SSD", destination("Xcode")]
        if !allowed.contains(target) { throw POSIXError(.EEXIST) }
    } else if errno != ENOENT {
        throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
    }
}

func point(_ link: String, to target: String) throws {
    if (try? files.destinationOfSymbolicLink(atPath: link)) == target { return }
    let next = base.appendingPathComponent(UUID().uuidString).path
    try files.createSymbolicLink(atPath: next, withDestinationPath: target)
    do {
        try checkLink(link)
        if rename(next, link) != 0 {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
    } catch {
        unlink(next)
        throw error
    }
    connected = false
}

func volumeMatches() -> Bool {
    let url = URL(fileURLWithPath: volume.path, isDirectory: true)
    let values = try? url.resourceValues(forKeys: [.volumeUUIDStringKey, .volumeURLKey])
    return values?.volumeUUIDString?.uppercased() == uuid && values?.volume?.path == url.path
}

func update() {
    route(mounted: volumeMatches(), verify: volumeMatches)
}

func route(mounted: Bool, verify: () -> Bool = { true }) {
    let useDisk = mounted && destinationsReady(probe: !connected || !pending.isEmpty)
    let data = xcode + "/DerivedData"
    do {
        try checkLink(current)
        if managesXcode { try checkLink(data) }
        try point(current, to: useDisk ? external : local)
        if managesXcode {
            try point(data, to: useDisk ? destination("Xcode") : xcode + "/.DerivedData-SSD")
        }
        if !useDisk { connected = false; return }
        if !connected {
            pending = Set(caches)
            connected = true
        }
        if pending.isEmpty && !retryCleanup { return }
        if !verify() || !destinationsReady(probe: false) { connected = false; return }
        let baseFD = open(base.path, directoryFlags)
        guard baseFD >= 0 else { throw systemError() }
        defer { close(baseFD) }
        if mkdirat(baseFD, "retired", 0o700) != 0 && errno != EEXIST { throw systemError() }
        let trash = openat(baseFD, "retired", directoryFlags)
        guard trash >= 0 else { throw systemError() }
        defer { discardRetired(trash) }
        for name in pending {
            do {
                try clearLocal(name, into: trash)
                pending.remove(name)
            } catch { NSLog("Cache cleanup (%@): %@", name, String((error as NSError).code)) }
        }
    } catch { NSLog("Cache routing: %@", String((error as NSError).code)) }
}

let center = NSWorkspace.shared.notificationCenter
for event in [NSWorkspace.didMountNotification, NSWorkspace.didUnmountNotification, NSWorkspace.didRenameVolumeNotification, NSWorkspace.didWakeNotification] {
    center.addObserver(forName: event, object: nil, queue: .main) { _ in update() }
}
update()
Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { _ in update() }
RunLoop.main.run()
