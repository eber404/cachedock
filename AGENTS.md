# CacheDock maintenance guide

Use English for documentation, code comments, messages, and tests.

## Find the right change point

| Task | Start here | Check alongside it |
| --- | --- | --- |
| Change volume detection | `update()` in `route.swift` | `choose_drive` in `setup.py` and `prepare_drive` in `drive.py` |
| Add a tool | `PATHS` and `TITLES` in `setup.py`, plus `defaults` in Swift | External directory name, Zsh environment variable, test fixture, and README table |
| Change Xcode routing | `destination(_:)` and `route(mounted:)` | Direct link target and local path passed to `clearLocal` |
| Change startup behavior | `ProgramArguments` in `local.cachedock.plist` | The installer appends the selected cache keys after the base path, mount path, and UUID. |

## Installation lifecycle

- `install.sh`, `deploy.zsh`, and `uninstall.sh` call `setup.py` with different actions. The generated plist holds the volume and active selection. Older plists imply all six tools, including versions that retained template placeholders after the UUID.
- `Installation.attach` moves original paths into `Originals`. `detach` restores them when a tool leaves the selection. The temporary SSD cache and the saved original serve different purposes.
- The installer holds a per-user lock and stages the executable before stopping the service. The `Changes` stack reverses link changes, backup moves, deselections, and service configuration changes if startup fails.
- Xcode uses a direct link. The Swift service handles that link only when Xcode is selected. The other tools share `current`.

## Trace a volume change

1. AppKit events and the timer call `update()` on the main queue. The mount path and UUID identify the volume. `destinationsReady` checks directory types, device identity, and write access.
2. `checkLink` inspects both paths before routing and each path again before replacement. `point` creates a temporary symlink and calls `rename` to replace the destination. A link change resets `connected`.
3. The first successful switch to the external drive populates `pending`. Each successful cleanup removes one entry. Failures stay in the set for the next update while other directories proceed.
4. `clearLocal` moves each directory into `retired` under a unique name and recreates the local directory. `discardRetired` walks the opened directory on a serial queue. It unlinks symlinks without traversing their targets. A failure sets `retryCleanup` on the main queue. This lets tools write to the SSD while earlier cleanup work finishes.

## Validate changes

Run these checks from the repository root.

```sh
swiftc -typecheck route.swift
plutil -lint local.cachedock.plist
zsh -n cachedock.zsh
zsh -n deploy.zsh
sh -n install.sh
sh -n uninstall.sh
/usr/bin/python3 -B test_setup.py
/usr/bin/python3 -B test_drive.py
python3 test.py
git diff --check
```

### Installation tests

`test_setup.py` runs in a temporary home under the checkout. It compiles the real executable, substitutes disk metadata, and mocks service start and stop. It exercises cache selection, installing without Oh My Zsh, reconfiguration, offline removal, and restoration after a failed launch.

`test_drive.py` covers volume identity, changes during setup, redirected directories, and the selected folder layout.

### Simulated volume changes

`test.py` compiles the portion of `route.swift` before AppKit initialization. It substitutes a temporary tree under `.local/` for the home directory, calls `route(mounted:)`, and waits for cleanup with `worker.sync {}`. Update the fixture when moving startup code or changing how the Xcode path is derived.

| Scenario | Expected result |
| --- | --- |
| Wrong UUID, missing directory, external symlink, or read-only directory | The local test file survives. |
| Regular file at `current` or `DerivedData` | The original contents survive both mount states. |
| Start without the volume | `current` points to `SSD` and `DerivedData` points to `.DerivedData-SSD`. |
| Create local files and connect the drive | Both links switch, local directories empty, and the external marker file stays intact. |
| Repeat routing while connected | Links stay stable and `pending` stays empty. |
| Disconnect and repeat | The second connection clears the new temporary files. |

### Inspect the installed service

The tracked plist is a template. Deployment generates the machine-specific configuration under `.local/`. Compare the running executable path with the generated location and inspect both installation links.

```sh
launchctl print "gui/$(id -u)/local.cachedock" | grep 'program ='
readlink "$HOME/Library/LaunchAgents/local.cachedock.plist"
readlink "$HOME/.oh-my-zsh/custom/cachedock.zsh"
```

Report checkout checks, simulated cycles, and observations from the running service separately.
