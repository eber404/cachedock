# ![CacheDock — A pixel art spaceship delivers folders to an orbital storage station](assets/orbital-dock.png)

CacheDock keeps development caches on an external drive while it's connected to your Mac. Unplug the drive and your tools use the internal SSD. Reconnect it and CacheDock switches back to the external caches, then deletes the temporary copies on the SSD.

## Install in three commands

Connect your external drive. On a Mac with the Xcode Command Line Tools, run these commands from the directory where you keep your projects.

```sh
git clone https://github.com/eber404/cachedock.git
cd cachedock
./install.sh
```

If you need the Apple developer tools, run `xcode-select --install`. The installer uses Apple's Python 3, Swift compiler, and macOS utilities.

1. Pick a mounted external volume by number. Press Return to use the first one.
2. Choose caches by number. For example, enter `1,3,6` for npm/npx, Go, and Xcode. Press Return to select all six on a first install or keep your current selection on later runs.

The installer creates the cache directories and symbolic links, builds the service, starts it immediately, and registers it for future logins. The checkout holds the executable and generated configuration in `.local/`. The LaunchAgent links to that location. Shell integration is automatic when the Oh My Zsh custom directory exists. Other shells and IDEs use the same default cache paths.

### Change the drive or cache selection

Run `./install.sh` again. CacheDock restores any paths you deselect. To switch drives, choose the new volume from the list. Existing external caches stay on their original drive.

### Uninstall

From the checkout, run `./uninstall.sh`. It stops the service, removes the installed links and generated executable and plist, and restores the original cache paths. The external drive can be disconnected. External cache files stay on the drive.

## What happens to my files?

On first setup, CacheDock moves existing cache directories, symlinks, and preexisting fallback directories into `~/Library/Application Support/CacheDock/Originals` on the internal SSD. They still occupy local space and stay available for restoration. Reconnection cleanup applies to temporary caches created while CacheDock is managing those paths.

| Event | Active drive | What happens to the caches |
| --- | --- | --- |
| Sign in with the external drive connected | External | CacheDock reuses the existing caches and clears local temporary files. |
| Disconnect the drive | Internal SSD | Tools rebuild the files they need locally. The external caches stay on the drive. |
| Reconnect the drive | External | CacheDock deletes the local caches in the background without copying them to the external drive. |

For example, running `npm install` away from your desk populates the local npm cache. When you reconnect the drive, CacheDock clears that cache. Your project's `node_modules` directory stays in place.

Before switching to the external drive, CacheDock checks the selected destinations and creates and removes a temporary file in each one. If a directory is missing, redirects elsewhere, or is read-only, the selected caches use the SSD until the checks pass.

If a regular file occupies either the `current` or `DerivedData` link path, CacheDock preserves the file and postpones switching and cleanup.

## Where are my caches right now?

Run this in Terminal to see which paths currently resolve to the external drive. Unselected tools keep their usual paths.

```sh
for cache in "$HOME/.npm" "$HOME/Library/Caches/go-build" \
  "$HOME/Library/Caches/pip" "$HOME/Library/Caches/Homebrew" \
  "$HOME/.cache/zig" "$HOME/Library/Developer/Xcode/DerivedData"
do
  printf '%s → %s\n' "$cache" "$(realpath "$cache")"
done
```

External destinations start with `/Volumes/<volume>/Caches`. Local destinations start with `~/Library/Application Support/CacheDock/SSD`, except for Xcode, which has its own local directory.

| Tool | Default path | External directory | Local directory |
| --- | --- | --- | --- |
| npm and npx | `~/.npm` | `npm` | `npm` |
| Go | `~/Library/Caches/go-build` | `go-build` | `go-build` |
| pip | `~/Library/Caches/pip` | `pip` | `pip` |
| Homebrew | `~/Library/Caches/Homebrew` | `homebrew` | `homebrew` |
| Zig | `~/.cache/zig` | `zig` | `zig` |
| Xcode | `~/Library/Developer/Xcode/DerivedData` | `Xcode/DerivedData` | `~/Library/Developer/Xcode/.DerivedData-SSD` |

## How CacheDock works on macOS

macOS starts the `local.cachedock` LaunchAgent at login. It responds when a volume mounts, unmounts, or changes its name, and when the Mac wakes from sleep. It also checks the drive every 15 seconds.

CacheDock identifies the volume by its mount path and UUID. Symbolic links redirect tools that use the default paths, including tools launched from IDEs. In Zsh, the functions in [cachedock.zsh](cachedock.zsh) also pass cache paths to tools through environment variables.

## Troubleshooting

**Is the service running?** Look for `state = running` in the first command's output. The second command shows the active cache root.

```sh
launchctl print "gui/$(id -u)/local.cachedock"
readlink "$HOME/Library/Application Support/CacheDock/current"
```

**Does Finder show the drive while CacheDock still uses the SSD?** Compare the mounted volume's UUID with the one stored in the LaunchAgent configuration. If they match, check that the selected external directories exist and are writable.

```sh
agent="$HOME/Library/LaunchAgents/local.cachedock.plist"
volume=$(plutil -extract ProgramArguments.2 raw -o - "$agent")
diskutil info -plist "$volume" | plutil -extract VolumeUUID raw -o - -
plutil -extract ProgramArguments.3 raw -o - "$agent"
```

**How much space do the local caches use?** The following command shows temporary caches and original directories separately.

```sh
du -sh "$HOME/Library/Application Support/CacheDock/Originals" "$HOME/Library/Application Support/CacheDock/SSD" \
  "$HOME/Library/Developer/Xcode/.DerivedData-SSD"
```

## Update an existing installation

With the configured drive connected, run these commands from your checkout to pull changes and rebuild with the same cache selection.

```sh
git pull --ff-only
./deploy.zsh
```

The [deployment script](deploy.zsh) checks the mounted volume against the saved UUID and mount path and uses the same [setup code](setup.py) as the interactive installer. To reload the optional Zsh integration in the current terminal, run `source ./cachedock.zsh`.
