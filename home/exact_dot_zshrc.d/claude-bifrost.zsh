#!/bin/zsh
# Local Bifrost gateway. Provider configuration and secrets are machine-local.
# CLAUDE_DIRECT=1 bypasses the gateway.
: ${CLAUDE_BIFROST_PORT:=4001}
# Strips advisor blocks when a subscription-limited request must reach Bifrost's fallbacks.
: ${CLAUDE_SANITIZER_PORT:=4002}
_claude_bifrost_up() {
  curl -sf -m 1 "http://127.0.0.1:${CLAUDE_BIFROST_PORT}/health" >/dev/null 2>&1
}
_claude_bifrost_available() {
  [[ -x "$HOME/.local/bin/bifrost" && -f "$HOME/.config/bifrost/secrets.env" ]]
}
_claude_bifrost_start() {
  _claude_bifrost_available || return 1
  (
    source "$HOME/.config/bifrost/secrets.env"
    local az_bin="$(command -v az 2>/dev/null)"
    [[ -n "$az_bin" ]] || az_bin="$HOME/.local/share/mise/installs/azure-cli/latest/bin/az"
    export BIFROST_REAL_AZ="$az_bin"
    export PATH="$HOME/.local/share/bifrost-az:${az_bin:h}:$PATH"
    mkdir -p "$HOME/.cache/bifrost"
    nohup "$HOME/.local/bin/bifrost" -host 127.0.0.1 -port "$CLAUDE_BIFROST_PORT"       -app-dir "$HOME/.config/bifrost" -log-level warn >>"$HOME/.cache/bifrost/proxy.log" 2>&1 &!
  )
  local i
  for i in {1..60}; do _claude_bifrost_up && return 0; sleep 0.5; done
  print -u2 "Bifrost did not start; see ~/.cache/bifrost/proxy.log"
  return 1
}
_claude_sanitizer_up() {
  curl -sf -m 1 "http://127.0.0.1:${CLAUDE_SANITIZER_PORT}/__sanitizer/health" >/dev/null 2>&1
}
_claude_sanitizer_start() {
  [[ -x "$HOME/.local/bin/bifrost-fallback-sanitizer" ]] || return 1
  mkdir -p "$HOME/.cache/bifrost"
  nohup "$HOME/.local/bin/bifrost-fallback-sanitizer" --port "$CLAUDE_SANITIZER_PORT" \
    --upstream "http://127.0.0.1:${CLAUDE_BIFROST_PORT}" >>"$HOME/.cache/bifrost/sanitizer.log" 2>&1 &!
  local i
  for i in {1..60}; do _claude_sanitizer_up && return 0; sleep 0.5; done
  print -u2 "Bifrost fallback sanitizer did not start; see ~/.cache/bifrost/sanitizer.log"
  return 1
}
# Without the sanitizer Claude Code talks to Bifrost directly; fallbacks then fail after an advisor call.
_claude_gateway_port() {
  if _claude_sanitizer_up || _claude_sanitizer_start; then
    print -r -- "$CLAUDE_SANITIZER_PORT"
  else
    print -r -- "$CLAUDE_BIFROST_PORT"
  fi
}
# Claude Code's hyperlink detection doesn't recognize TERM_PROGRAM=herdr yet
# (anthropics/claude-code#101490), so it prints bare URLs; force OSC 8 links there only.
_claude_hyperlink_env() {
  reply=()
  [[ "$TERM_PROGRAM" == herdr && -z "${FORCE_HYPERLINK+x}" ]] && reply=(FORCE_HYPERLINK=1)
}
_claude_direct() {
  local -a reply
  _claude_hyperlink_env
  env -u ANTHROPIC_BASE_URL -u ANTHROPIC_CUSTOM_HEADERS "${reply[@]}" command claude "$@"
}
claude() {
  if [[ -n "$CLAUDE_DIRECT" ]]; then
    _claude_direct "$@"
    return
  fi
  # Gateway is an optimization, never a gate: fall back to direct if absent.
  if ! _claude_bifrost_up; then
    if ! _claude_bifrost_available; then
      local why=()
      [[ -x "$HOME/.local/bin/bifrost" ]] || why+=("missing ~/.local/bin/bifrost")
      [[ -f "$HOME/.config/bifrost/secrets.env" ]] || why+=("missing ~/.config/bifrost/secrets.env")
      print -u2 "claude: Bifrost gateway not set up (${(j:, :)why}); running direct. Silence with CLAUDE_DIRECT=1."
      _claude_direct "$@"
      return
    fi
    if ! _claude_bifrost_start; then
      print -u2 "Bifrost unavailable; running claude directly."
      _claude_direct "$@"
      return
    fi
  fi
  # OAuth stays owned by Claude Code; never replace it with a gateway token.
  local headers="${ANTHROPIC_CUSTOM_HEADERS:-}"
  headers="$(printf '%s\n' "$headers" | grep -ivE '^x-litellm-api-key:|^x-bf-direct-key:' )"
  local -a reply
  _claude_hyperlink_env
  ENABLE_TOOL_SEARCH="${ENABLE_TOOL_SEARCH:-true}" ANTHROPIC_BASE_URL="http://127.0.0.1:$(_claude_gateway_port)/anthropic"   ANTHROPIC_CUSTOM_HEADERS="$headers" env "${reply[@]}" command claude "$@"
}
claude-proxy() {
  case "$1" in
    status)
      _claude_bifrost_up && print "Bifrost up: http://127.0.0.1:${CLAUDE_BIFROST_PORT}" || print "Bifrost down"
      _claude_sanitizer_up && print "Sanitizer up: http://127.0.0.1:${CLAUDE_SANITIZER_PORT}" || print "Sanitizer down" ;;
    start) { _claude_bifrost_up || _claude_bifrost_start } && { _claude_sanitizer_up || _claude_sanitizer_start } ;;
    logs) tail -f "$HOME/.cache/bifrost/proxy.log" "$HOME/.cache/bifrost/sanitizer.log" ;;
    *) print -u2 "usage: claude-proxy {status|start|logs}"; return 2 ;;
  esac
}
