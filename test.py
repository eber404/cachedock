"""Run mount cycles against a disposable tree inside the checkout."""
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parent
source = (root / "route.swift").read_text().split("let center =")[0]
source = source.replace("files.homeDirectoryForCurrentUser", "base")
source += """
let dataLink = xcode + "/DerivedData"
let sentinel = local + "/npm/keep"
try "local".write(toFile: sentinel, atomically: false, encoding: .utf8)

func expectLocal() throws {
    worker.sync {}
    let root = try files.destinationOfSymbolicLink(atPath: current)
    let data = try files.destinationOfSymbolicLink(atPath: dataLink)
    assert(root == local && data == xcode + "/.DerivedData-SSD")
    assert(files.fileExists(atPath: sentinel))
}

update() // The test UUID differs from the mounted filesystem.
try expectLocal()
let outside = base.appendingPathComponent("outside").path
try files.createDirectory(atPath: outside, withIntermediateDirectories: true)
for folder in [external, external + "/Xcode", destination("Xcode"), destination("npm")] {
    let saved = folder + ".saved"
    try files.moveItem(atPath: folder, toPath: saved)
    route(mounted: true)
    try expectLocal()
    try files.createSymbolicLink(atPath: folder, withDestinationPath: outside)
    route(mounted: true)
    try expectLocal()
    try files.removeItem(atPath: folder)
    try files.moveItem(atPath: saved, toPath: folder)
}
let pip = destination("pip")
assert(chmod(pip, 0o555) == 0)
route(mounted: true)
try expectLocal()
assert(chmod(pip, 0o755) == 0)
for link in [current, dataLink] {
    try files.removeItem(atPath: link)
    try "preserve".write(toFile: link, atomically: false, encoding: .utf8)
    for mounted in [true, false] {
        route(mounted: mounted)
        worker.sync {}
        let value = try String(contentsOfFile: link, encoding: .utf8)
        assert(value == "preserve" && files.fileExists(atPath: sentinel))
    }
    try files.removeItem(atPath: link)
    route(mounted: false)
    try expectLocal()
}
print("Invalid UUID, missing folders, symlinks, read-only folder and file conflicts passed")
for link in [current, dataLink] {
    try files.removeItem(atPath: link)
    try files.createSymbolicLink(atPath: link, withDestinationPath: outside)
    route(mounted: true)
    worker.sync {}
    let target = try files.destinationOfSymbolicLink(atPath: link)
    assert(target == outside && files.fileExists(atPath: sentinel))
    try files.removeItem(atPath: link)
    route(mounted: false)
}
route(mounted: true, verify: { false })
worker.sync {}
assert(files.fileExists(atPath: sentinel))
route(mounted: false)
try files.createSymbolicLink(atPath: retired, withDestinationPath: outside)
try "preserve".write(toFile: outside + "/marker", atomically: false, encoding: .utf8)
route(mounted: true)
worker.sync {}
assert(files.fileExists(atPath: outside + "/marker") && files.fileExists(atPath: sentinel))
try files.removeItem(atPath: retired)
route(mounted: false)
let deep = local + "/npm/subfolder/nested"
try files.createDirectory(atPath: deep, withIntermediateDirectories: true)
try files.createSymbolicLink(atPath: deep + "/link", withDestinationPath: outside)
for online in [false, true, false, true] {
    route(mounted: online)
    worker.sync {}
    let data = xcode + "/DerivedData"
    let path = try files.destinationOfSymbolicLink(atPath: data)
    let root = try files.destinationOfSymbolicLink(atPath: current)
    assert(path == (online ? external + "/Xcode/DerivedData" : xcode + "/.DerivedData-SSD"))
    assert(root == (online ? external : local))
    if online {
        for folder in [local + "/npm", local + "/pip", xcode + "/.DerivedData-SSD", retired] {
            let items = try files.contentsOfDirectory(atPath: folder)
            assert(items.isEmpty)
        }
        assert(files.fileExists(atPath: outside + "/marker"))
        assert(pending.isEmpty)
        route(mounted: online)
        assert(pending.isEmpty)
    } else {
        for folder in [current + "/npm", data] {
            try "test".write(toFile: folder + "/test", atomically: false, encoding: .utf8)
        }
        try files.createSymbolicLink(atPath: current + "/npm/reference", withDestinationPath: external)
    }
}
"""
(root / ".local").mkdir(exist_ok=True)
with TemporaryDirectory(dir=root / ".local") as directory:
    base = Path(directory)
    volume = base / "Disk"
    for name in ["npm", "pip", "go-build", "zig", "homebrew", "Xcode/DerivedData"]:
        (volume / "Caches" / name).mkdir(parents=True)
    (base / "SSD/npm").mkdir(parents=True)
    (base / "Library/Developer/Xcode/.DerivedData-SSD").mkdir(parents=True)
    marker = volume / "Caches/npm/marker"
    marker.write_text("external")
    binary = base / "test"
    run(["swiftc", "-", "-o", binary], input=source, text=True, check=True)
    run([binary, base, volume, "TEST"], check=True)
    assert marker.read_text() == "external"
    print("Two simulated cycles passed")
