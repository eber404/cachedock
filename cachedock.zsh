# Follow the same cache root as the LaunchAgent.
_cachedock_command() {
  emulate -L zsh
  local tool="$1" cache_variable="$2" cache_folder="$3"
  shift 3
  local root="$HOME/Library/Application Support/CacheDock/current"
  local cache="$root/$cache_folder"
  local -A paths=(npm "$HOME/.npm" zig "$HOME/.cache/zig" pip "$HOME/Library/Caches/pip"
    go-build "$HOME/Library/Caches/go-build" homebrew "$HOME/Library/Caches/Homebrew")
  local default_path="${paths[$cache_folder]}"
  if [[ -L "$default_path" && "$default_path" -ef "$cache" && ! -v "$cache_variable" && -d "$cache" && -w "$cache" && ! -L "$cache" ]] &&
      [[ "$cache_variable" != npm_config_cache || ! -v NPM_CONFIG_CACHE ]]; then
    local -x "$cache_variable=$cache"
  fi

  command "$tool" "$@"
}

npm() { _cachedock_command npm npm_config_cache npm "$@"; }
npx() { _cachedock_command npx npm_config_cache npm "$@"; }
go() { _cachedock_command go GOCACHE go-build "$@"; }
pip() { _cachedock_command pip PIP_CACHE_DIR pip "$@"; }
pip3() { _cachedock_command pip3 PIP_CACHE_DIR pip "$@"; }
zig() { _cachedock_command zig ZIG_GLOBAL_CACHE_DIR zig "$@"; }

brew() {
  case "${1-}" in
    --prefix|--repository|--version|shellenv) command brew "$@" ;;
    *) _cachedock_command brew HOMEBREW_CACHE homebrew "$@" ;;
  esac
}
