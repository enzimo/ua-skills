# shellcheck shell=bash disable=SC2034
# lib.sh - shared by the Mac step scripts beside it, by the Linux and Windows
# ones (linux/lib.sh and windows/lib.sh source it), and by the T3 fleet helpers.
# Sourced, not run.
#
# Every step takes the machine's config folder (made by new-config.sh). Its
# headless.conf (or legacy headless.env) names how to reach the machine and
# where every secret lives; it holds NO secrets itself:
#   ADDRESS=192.168.1.20            the machine's address, Tailscale IP, or name
#   LOGIN=admin                     the admin account
#   PASSWORD_REF=op:...             the store entry with the admin password
#   SSH_AGENT_PUBKEY=authorized_key.pub
#                                   preferred: public key for a secret-store SSH agent
#   SSH_KEY_REF=op:...              preferred: store entry holding the SSH private key
#   SSH_PASSPHRASE_REF=...          optional: store entry holding the SSH key passphrase
#   SSH_PUBKEY=authorized_key.pub   public key matching SSH_KEY_REF
#   SSH_KEY=~/.ssh/id_ed25519       legacy fallback only; prefer SSH_KEY_REF or SSH_AGENT_PUBKEY
#   TAILSCALE_KEY_REF=...           optional: store entry with a Tailscale auth key
#   TAILSCALE_LOGIN_SERVER=         optional: a control server other than Tailscale's
set -euo pipefail
# shellcheck disable=SC2034 # the step scripts use these

SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REMOTE_SRC="$SCRIPTS/mac/remote"
NIX=/nix/var/nix/profiles/default/bin/nix

die() { echo "headless: $*" >&2; exit 1; }
say() { echo "headless: $*"; }

# Which account names LOGIN may be; Windows sets its own.
LOGIN_PATTERN='^[a-z0-9_][a-z0-9_-]*$'
LOGIN_RULE="a plain account name"

# Transient runtime state cleaned up on EXIT/INT/TERM and before re-exec.
_HEADLESS_TEMP_DIRS=()
_HEADLESS_AGENT_PID=""
_HEADLESS_LAST_TMP=""

# Call without command substitution (sets _HEADLESS_LAST_TMP) so the parent
# shell records every temp directory in _HEADLESS_TEMP_DIRS for cleanup.
_headless_mktemp_dir() {
  local base=""
  if [ -d /dev/shm ] && [ -w /dev/shm ]; then
    base="/dev/shm"
  fi
  local d
  if [ -n "$base" ]; then
    d="$(mktemp -d "$base/headless-XXXXXX")"
  else
    d="$(mktemp -d)"
  fi
  chmod 0700 "$d"
  _HEADLESS_TEMP_DIRS+=("$d")
  _HEADLESS_LAST_TMP="$d"
}

# Executable temp directory (for SSH_ASKPASS helpers; avoids noexec /dev/shm).
_headless_mktemp_exec_dir() {
  local d
  d="$(mktemp -d)"
  chmod 0700 "$d"
  _HEADLESS_TEMP_DIRS+=("$d")
  _HEADLESS_LAST_TMP="$d"
}

_headless_cleanup() {
  if [ -n "${_HEADLESS_AGENT_PID-}" ]; then
    kill "$_HEADLESS_AGENT_PID" 2> /dev/null || true
    _HEADLESS_AGENT_PID=""
  fi
  local d
  for d in "${_HEADLESS_TEMP_DIRS[@]-}"; do
    [ -n "$d" ] && [ -d "$d" ] && rm -rf "$d"
  done
  _HEADLESS_TEMP_DIRS=()
}
trap _headless_cleanup EXIT INT TERM

_resolve_config_path() {
  local raw="$1"
  case "$raw" in
    "~/"*) printf '%s\n' "$HOME/${raw#\~/}" ;;
    /*) printf '%s\n' "$raw" ;;
    *) printf '%s\n' "$CONFIG/$raw" ;;
  esac
}

# _materialize_ssh_key: materialize SSH_KEY_REF from the credential store into
# an ephemeral 0600 file (preferring /dev/shm), optionally unlocking it into an
# ephemeral private ssh-agent using SSH_PASSPHRASE_REF.
_materialize_ssh_key() {
  local tmp key_file
  _headless_mktemp_dir
  tmp="$_HEADLESS_LAST_TMP"
  key_file="$tmp/identity"
  "$SCRIPTS/secret-run.sh" --fd 5 "$SSH_KEY_REF" -- \
    /bin/sh -c 'umask 077; cat <&5 > "$1"' _ "$key_file" \
    || die "could not read SSH private key from $SSH_KEY_REF"
  chmod 0600 "$key_file"
  [ -s "$key_file" ] || die "the store gave an empty SSH private key for $SSH_KEY_REF"
  # OpenSSH requires a trailing newline on PEM/OpenSSH private keys.
  if [ "$(tail -c 1 "$key_file" | wc -l)" -eq 0 ]; then
    printf '\n' >> "$key_file"
  fi
  SSH_KEY="$key_file"

  if [ -n "$SSH_PASSPHRASE_REF" ]; then
    local exec_tmp askpass sock
    _headless_mktemp_exec_dir
    exec_tmp="$_HEADLESS_LAST_TMP"
    askpass="$exec_tmp/ssh-pass-askpass"
    printf '#!/bin/sh\nprintf "%%s\\n" "$HEADLESS_ASKPASS_SECRET"\n' > "$askpass"
    chmod 0700 "$askpass"
    sock="$tmp/agent.sock"
    # Start a private ssh-agent scoped to this script invocation.
    eval "$(ssh-agent -a "$sock" -s)" > /dev/null
    _HEADLESS_AGENT_PID="$SSH_AGENT_PID"
    export SSH_AUTH_SOCK="$sock"
    "$SCRIPTS/secret-run.sh" --fd 6 "$SSH_PASSPHRASE_REF" -- \
      /bin/sh -c 'IFS= read -r p <&6 || true; exec 6<&-; [ -n "$p" ] || exit 1; HEADLESS_ASKPASS_SECRET="$p" SSH_ASKPASS="$1" SSH_ASKPASS_REQUIRE=force DISPLAY=headless:0 ssh-add "$2" < /dev/null' \
      _ "$askpass" "$key_file" > /dev/null 2>&1 \
      || die "could not unlock SSH key from $SSH_KEY_REF with passphrase in $SSH_PASSPHRASE_REF"
    # Remove the unencrypted key file once loaded into the private ssh-agent,
    # keeping only the public key for IdentitiesOnly selection.
    rm -f "$key_file"
    SSH_KEY="$SSH_PUBKEY_FILE"
  else
    if ! ssh-keygen -y -P '' -f "$key_file" > /dev/null 2>&1; then
      die "SSH key from $SSH_KEY_REF has a passphrase; set SSH_PASSPHRASE_REF in headless.conf or use a secret-store SSH agent (SSH_AGENT_PUBKEY)"
    fi
  fi
}

_pubkey_blob() {
  local line blob
  line="$(head -n 1 "$1" | tr -d '\r')"
  blob="$(printf '%s\n' "$line" | awk '{ print $2 }')"
  [ -n "$blob" ] || die "$1 does not contain a valid OpenSSH public key line"
  printf '%s\n' "$blob"
}

# load_config DIR: read DIR/headless.conf (or legacy DIR/headless.env) into
# ADDRESS, LOGIN, SSH_* and *_REF variables, and set SSH_OPTS.
load_config() {
  CONFIG="$(cd "${1:?give the config folder of the machine}" && pwd)"
  local env="$CONFIG/headless.conf"
  if [ ! -f "$env" ] && [ -f "$CONFIG/headless.env" ]; then
    env="$CONFIG/headless.env"
  fi
  [ -f "$env" ] || die "$CONFIG has no headless.conf (or headless.env); run new-config.sh first"
  conf() { sed -n "s/^$1=//p" "$env" | tail -n 1; }
  ADDRESS="$(conf ADDRESS)"
  LOGIN="$(conf LOGIN)"
  SSH_AGENT_PUBKEY="$(conf SSH_AGENT_PUBKEY)"
  SSH_KEY_REF="$(conf SSH_KEY_REF)"
  SSH_PASSPHRASE_REF="$(conf SSH_PASSPHRASE_REF)"
  SSH_PUBKEY="$(conf SSH_PUBKEY)"
  SSH_KEY="$(conf SSH_KEY)"
  PASSWORD_REF="$(conf PASSWORD_REF)"
  TAILSCALE_KEY_REF="$(conf TAILSCALE_KEY_REF)"
  TAILSCALE_LOGIN_SERVER="$(conf TAILSCALE_LOGIN_SERVER)"

  [[ "$ADDRESS" =~ ^[A-Za-z0-9.:_-]+$ ]] || die "ADDRESS in $(basename "$env") is not a plain address"
  [[ "$LOGIN" =~ $LOGIN_PATTERN ]] || die "LOGIN in $(basename "$env") must be $LOGIN_RULE"
  [ -n "$PASSWORD_REF" ] || die "PASSWORD_REF in $(basename "$env") is empty"
  [ -z "$TAILSCALE_LOGIN_SERVER" ] || [[ "$TAILSCALE_LOGIN_SERVER" =~ ^https?://[A-Za-z0-9.:/_-]+$ ]] \
    || die "TAILSCALE_LOGIN_SERVER in $(basename "$env") is not an http(s) address"

  if [ -n "$SSH_AGENT_PUBKEY" ]; then
    SSH_AUTH_MODE="agent"
    SSH_PUBKEY_FILE="$(_resolve_config_path "$SSH_AGENT_PUBKEY")"
    [ -f "$SSH_PUBKEY_FILE" ] || die "SSH_AGENT_PUBKEY $SSH_PUBKEY_FILE is missing"
    if [ -z "${SSH_AUTH_SOCK-}" ]; then
      die "SSH_AGENT_PUBKEY requires a running secret-store SSH agent (SSH_AUTH_SOCK is unset)"
    fi
    local key_blob
    key_blob="$(_pubkey_blob "$SSH_PUBKEY_FILE")"
    if ! ssh-add -L 2> /dev/null | grep -qF -- "$key_blob"; then
      die "the key in $SSH_PUBKEY_FILE is not loaded in SSH_AUTH_SOCK; unlock your credential store's SSH agent"
    fi
    SSH_KEY="$SSH_PUBKEY_FILE"
  elif [ -n "$SSH_KEY_REF" ]; then
    SSH_AUTH_MODE="store"
    if [ -n "$SSH_PUBKEY" ]; then
      SSH_PUBKEY_FILE="$(_resolve_config_path "$SSH_PUBKEY")"
    else
      SSH_PUBKEY_FILE="$CONFIG/authorized_key.pub"
    fi
    [ -f "$SSH_PUBKEY_FILE" ] || die "SSH_PUBKEY $SSH_PUBKEY_FILE is missing"
    _materialize_ssh_key
  else
    SSH_AUTH_MODE="file"
    [ -n "$SSH_KEY" ] || die "configure SSH_KEY_REF, SSH_AGENT_PUBKEY, or SSH_KEY in $(basename "$env")"
    case "$SSH_KEY" in "~/"*) SSH_KEY="$HOME/${SSH_KEY#\~/}" ;; esac
    SSH_PUBKEY_FILE="$SSH_KEY.pub"
    [ -f "$SSH_KEY" ] && [ -f "$SSH_PUBKEY_FILE" ] || die "SSH_KEY $SSH_KEY or its .pub is missing"
    if ! ssh-keygen -y -P '' -f "$SSH_KEY" > /dev/null 2>&1; then
      local key_blob
      key_blob="$(_pubkey_blob "$SSH_PUBKEY_FILE")"
      if ! ssh-add -L 2> /dev/null | grep -qF -- "$key_blob"; then
        die "$SSH_KEY has a passphrase and is not loaded in ssh-agent; store the key in a credential store (--ssh-key-ref or --ssh-agent-pubkey) or run: ssh-add $SSH_KEY"
      fi
    fi
  fi

  KNOWN_HOSTS="$CONFIG/known_hosts"
  SSH_OPTS=(-o "UserKnownHostsFile=\"$KNOWN_HOSTS\"" -o StrictHostKeyChecking=yes
    -o IdentitiesOnly=yes -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=15
    -o ServerAliveInterval=15 -o LogLevel=ERROR)
}

# on COMMAND: run COMMAND on the machine as LOGIN, by key.
on() { ssh "${SSH_OPTS[@]}" "$LOGIN@$ADDRESS" "$@"; }

# What first_sign_in and key_works run on the machine. A platform whose
# shell is not POSIX (Windows) sets its own before calling them.
KEY_PROBE=true
ADD_KEY_COMMAND='umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; IFS= read -r k; grep -qxF "$k" ~/.ssh/authorized_keys || printf "%s\n" "$k" >> ~/.ssh/authorized_keys'
HOST_KEY_FILE=/etc/ssh/ssh_host_ed25519_key.pub

# key_works: true when key sign-in works. need_key: stop unless it does.
key_works() { [ -s "$KNOWN_HOSTS" ] && on "$KEY_PROBE" > /dev/null 2>&1; }
need_key() {
  key_works || die "key sign-in to $LOGIN@$ADDRESS does not work; run connect.sh first"
}

# first_sign_in HINT: pin the machine's ed25519 host key in the config
# folder on first use (and refuse a changed one), then, unless key sign-in
# already works, sign in once with the password from the store and add
# your public key. HINT says what to check when the machine gives no key.
first_sign_in() {
  local scanned
  scanned="$(ssh-keyscan -T 10 -t ed25519 "$ADDRESS" 2> /dev/null | grep -v '^#' || true)"
  [ "$(printf '%s\n' "$scanned" | grep -c .)" -eq 1 ] || die "$ADDRESS gave no single ed25519 host key; $1"
  if [ -s "$KNOWN_HOSTS" ]; then
    [ "$(cut -d' ' -f2- < "$KNOWN_HOSTS")" = "$(printf '%s\n' "$scanned" | cut -d' ' -f2-)" ] \
      || die "$ADDRESS now shows a different host key than the one pinned in $KNOWN_HOSTS; stop and find out why"
  else
    printf '%s\n' "$scanned" > "$KNOWN_HOSTS"
    say "pinned host key $(ssh-keygen -lf "$KNOWN_HOSTS" | awk '{ print $2 }') (compare it at the machine with: ssh-keygen -lf $HOST_KEY_FILE)"
  fi

  if key_works; then
    say "key sign-in already works for $LOGIN@$ADDRESS"
    return 0
  fi
  with_secrets "${FIRST_SIGN_IN_ARGS[@]}"
  read_password
  local tmp pub rc=0
  _headless_mktemp_exec_dir
  tmp="$_HEADLESS_LAST_TMP"
  printf '#!/bin/sh\nprintf "%%s\\n" "$HEADLESS_ASKPASS_SECRET"\n' > "$tmp/askpass"
  chmod 0700 "$tmp/askpass"
  pub="$(head -n 1 "$SSH_PUBKEY_FILE")"
  printf '%s\n' "$pub" | HEADLESS_ASKPASS_SECRET="$PASSWORD" SSH_ASKPASS="$tmp/askpass" SSH_ASKPASS_REQUIRE=force \
    ssh -o "UserKnownHostsFile=\"$KNOWN_HOSTS\"" -o StrictHostKeyChecking=yes -o PubkeyAuthentication=no \
      -o PreferredAuthentications=password,keyboard-interactive -o NumberOfPasswordPrompts=1 \
      -o ConnectTimeout=15 -o LogLevel=ERROR "$LOGIN@$ADDRESS" "$ADD_KEY_COMMAND" \
    || rc=$?
  [ "$rc" != 3 ] || die "$LOGIN on $ADDRESS is not an administrator; the skill needs an administrator account"
  [ "$rc" != 127 ] || die "$ADDRESS signed $LOGIN in but could not run the command that adds your key; it does not run the system this part of the skill is for"
  [ "$rc" = 0 ] || die "password sign-in to $LOGIN@$ADDRESS failed; check the password in $PASSWORD_REF and that SSH allows $LOGIN to sign in with a password"
  unset PASSWORD
  key_works || die "your key was added but key sign-in still fails"
  say "added your key to $LOGIN@$ADDRESS; key sign-in works"
}

# tar_c ARGS...: tar to standard output, without the macOS extended
# attributes that GNU tar (or Windows' tar) on the machine would warn about.
tar_c() {
  if tar --version 2> /dev/null | grep -q bsdtar; then
    COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata -cf - "$@"
  else
    tar -cf - "$@"
  fi
}

# copy_remote: put the remote step scripts in ~/.headless/remote: the
# shared ones (scripts/remote) and this platform's.
copy_remote() {
  tar -cf - -C "$SCRIPTS/remote" . -C "$REMOTE_SRC" . | on 'rm -rf ~/.headless/remote && mkdir -p -m 0700 ~/.headless/remote && tar -xf - -C ~/.headless/remote'
}

# with_secrets "$@": run this script again with the admin password on
# descriptor 3 (and, when NEED_TAILSCALE_KEY=1 and a key entry is set, the
# Tailscale auth key on descriptor 4), unless that already happened.
with_secrets() {
  [ "${HEADLESS_SECRETS_WIRED-}" = 1 ] && return 0
  # Clean any ephemeral SSH key dir/agent before exec replaces this shell.
  _headless_cleanup
  export HEADLESS_SECRETS_WIRED=1
  if [ "${NEED_TAILSCALE_KEY-}" = 1 ] && [ -n "$TAILSCALE_KEY_REF" ]; then
    exec "$SCRIPTS/secret-run.sh" "$PASSWORD_REF" -- \
      "$SCRIPTS/secret-run.sh" --fd 4 "$TAILSCALE_KEY_REF" -- "$0" "$@"
  fi
  exec "$SCRIPTS/secret-run.sh" "$PASSWORD_REF" -- "$0" "$@"
}

# read_password: the password from descriptor 3 into PASSWORD (this shell
# only; never exported, never printed).
read_password() {
  PASSWORD=""
  IFS= read -r PASSWORD <&3 || true
  exec 3<&-
  [ -n "$PASSWORD" ] || die "the store gave no password for $PASSWORD_REF"
}

# as_root COMMAND: run COMMAND on the machine as root, the password piped
# to sudo -S. Lines given in EXTRA_STDIN follow a STDIN_MARK line: sudo
# reads no password when it needs none, so COMMAND skips to that line
# before reading its own input (remote/*.sh do).
STDIN_MARK=--headless-stdin--
as_root() {
  { printf '%s\n' "$PASSWORD"; [ -z "${EXTRA_STDIN-}" ] || printf '%s\n%s\n' "$STDIN_MARK" "$EXTRA_STDIN"; } \
    | on "sudo -S -p '' $1"
}

_reject_env_inside_dir() {
  local ref="$1" dir="$2"
  case "$ref" in
    env:*)
      local f="${ref#env:}"; f="${f%:*}"
      case "$f" in "~/"*) f="$HOME/${f#\~/}" ;; esac
      local dir_phys probe suffix="" resolved
      dir_phys="$(cd -P "$dir" 2> /dev/null && pwd -P)" || dir_phys="$dir"
      probe="$(dirname "$f")"
      while [ ! -d "$probe" ] && [ "$probe" != "/" ] && [ "$probe" != "." ]; do
        suffix="/$(basename "$probe")$suffix"
        probe="$(dirname "$probe")"
      done
      resolved="$(cd -P "$probe" 2> /dev/null && pwd -P)$suffix"
      case "$resolved/" in
        "$dir_phys"/*) die "keep any env file outside the config folder, so it is never copied or committed" ;;
      esac ;;
  esac
}

_extract_pubkey_line() {
  local src="$1" expanded="$1"
  case "$expanded" in "~/"*) expanded="$HOME/${expanded#\~/}" ;; esac
  if [ -f "$expanded" ]; then
    head -n 1 "$expanded" | tr -d '\r' | cut -d' ' -f1-3
  else
    printf '%s\n' "$src" | head -n 1 | tr -d '\r'
  fi
}

# new_config DIR OPTION...: new-config.sh's work, for each platform's
# entry point. Tailscale is ON by default (use --no-tailscale to opt out).
new_config() {
  local DIR="${1:?usage: new-config.sh DIR --address ADDRESS --login LOGIN --password-ref REF [options]}"
  shift
  local ADDRESS="" LOGIN="" PASSWORD_REF=""
  local SSH_AGENT_PUBKEY="" SSH_KEY_REF="" SSH_PASSPHRASE_REF="" SSH_PUBKEY="" SSH_KEY=""
  local HOST_NAME="" AUTO_LOGIN=true KEY_ONLY=true TAILSCALE=true
  local TAILSCALE_KEY_REF="" TAILSCALE_LOGIN_SERVER=""
  local OFF=" " PUBKEY="" pub_src="" f e v host_json=null extras_json=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --address) ADDRESS="${2-}"; shift 2 ;;
      --login) LOGIN="${2-}"; shift 2 ;;
      --password-ref) PASSWORD_REF="${2-}"; shift 2 ;;
      --ssh-agent-pubkey) SSH_AGENT_PUBKEY="${2-}"; shift 2 ;;
      --ssh-key-ref) SSH_KEY_REF="${2-}"; shift 2 ;;
      --ssh-passphrase-ref) SSH_PASSPHRASE_REF="${2-}"; shift 2 ;;
      --ssh-pubkey) SSH_PUBKEY="${2-}"; shift 2 ;;
      --ssh-key) SSH_KEY="${2-}"; shift 2 ;;
      --host-name) HOST_NAME="${2-}"; shift 2 ;;
      --no-auto-login) AUTO_LOGIN=false; shift ;;
      --keep-password-ssh) KEY_ONLY=false; shift ;;
      --tailscale) TAILSCALE=true; shift ;;
      --no-tailscale) TAILSCALE=false; shift ;;
      --tailscale-key-ref) TAILSCALE_KEY_REF="${2-}"; shift 2 ;;
      --tailscale-login-server) TAILSCALE_LOGIN_SERVER="${2-}"; shift 2 ;;
      --extra-off)
        [[ " ${EXTRAS[*]} " == *" ${2-} "* ]] || die "unknown extra '${2-}'; extras are ${EXTRAS[*]}"
        OFF="$OFF${2} "; shift 2 ;;
      *) die "unknown option $1" ;;
    esac
  done

  [[ "$ADDRESS" =~ ^[A-Za-z0-9.:_-]+$ ]] || die "--address must be a plain address or name"
  [[ "$LOGIN" =~ $LOGIN_PATTERN ]] || die "--login must be $LOGIN_RULE"
  [ "$LOGIN" != root ] || die "--login must be an admin account other than root"
  [ -n "$PASSWORD_REF" ] || die "--password-ref names the store entry holding the password"
  for v in "$PASSWORD_REF" "$SSH_KEY_REF" "$SSH_PASSPHRASE_REF" "$TAILSCALE_KEY_REF" "$SSH_KEY"; do
    case "$v" in
      *$'\n'* | *$'\r'*) die "configuration values must be single-line" ;;
    esac
  done
  [ -z "$HOST_NAME" ] || [[ "$HOST_NAME" =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,62}$ ]] || die "--host-name must be letters, digits and dashes"
  [ -z "$TAILSCALE_LOGIN_SERVER" ] || [[ "$TAILSCALE_LOGIN_SERVER" =~ ^https?://[A-Za-z0-9.:/_-]+$ ]] || die "--tailscale-login-server must be an http(s) address"

  local conf_agent_pubkey="" conf_pubkey="" conf_ssh_key=""
  if [ -n "$SSH_AGENT_PUBKEY" ]; then
    PUBKEY="$(_extract_pubkey_line "$SSH_AGENT_PUBKEY")"
    conf_agent_pubkey="authorized_key.pub"
  elif [ -n "$SSH_KEY_REF" ]; then
    [ -n "$SSH_PUBKEY" ] || die "--ssh-key-ref requires --ssh-pubkey (a .pub file or public key line)"
    PUBKEY="$(_extract_pubkey_line "$SSH_PUBKEY")"
    conf_pubkey="authorized_key.pub"
  else
    [ -n "$SSH_KEY" ] || SSH_KEY="~/.ssh/id_ed25519"
    local key_path="$SSH_KEY"
    case "$key_path" in "~/"*) key_path="$HOME/${key_path#\~/}" ;; esac
    [ -f "$key_path.pub" ] || die "$key_path.pub does not exist; store an SSH key in your credential store (--ssh-key-ref + --ssh-pubkey, or --ssh-agent-pubkey) or generate a key first"
    PUBKEY="$(head -n 1 "$key_path.pub" | tr -d '\r' | cut -d' ' -f1-3)"
    conf_ssh_key="$SSH_KEY"
    say "note: prefer storing the SSH private key in a credential store (--ssh-key-ref or --ssh-agent-pubkey) rather than keeping an on-disk key file"
  fi
  { [[ "$PUBKEY" =~ ^[a-z0-9@.-]+\ [A-Za-z0-9+/=]+(\ [[:print:]]*)?$ ]] && [[ "$PUBKEY" != *\"* ]] && [[ "$PUBKEY" != *\\* ]]; } \
    || die "public key is not a plain OpenSSH public key line"

  mkdir -p "$DIR"
  DIR="$(cd "$DIR" && pwd)"
  _reject_env_inside_dir "$PASSWORD_REF" "$DIR"
  _reject_env_inside_dir "$SSH_KEY_REF" "$DIR"
  _reject_env_inside_dir "$SSH_PASSPHRASE_REF" "$DIR"
  _reject_env_inside_dir "$TAILSCALE_KEY_REF" "$DIR"

  if [ -n "$conf_agent_pubkey" ] || [ -n "$conf_pubkey" ]; then
    printf '%s\n' "$PUBKEY" > "$DIR/authorized_key.pub"
  fi

  if [ -n "$TEMPLATE" ]; then
    for f in ${TEMPLATE_FILES:-flake.nix machine.nix}; do
      [ -e "$DIR/$f" ] || cp "$TEMPLATE/$f" "$DIR/$f"
    done
  fi

  [ -z "$HOST_NAME" ] || host_json="\"$HOST_NAME\""
  for e in "${EXTRAS[@]}"; do
    v=true
    [[ "$OFF" != *" $e "* ]] || v=false
    extras_json="$extras_json${extras_json:+,}
    \"$e\": $v"
  done
  cat > "$DIR/settings.json" <<JSON
{
  "user": "$LOGIN",
  "hostName": $host_json,
  "sshKeys": [
    "$PUBKEY"
  ],
  "keyOnlySsh": $KEY_ONLY,
  "autoLogin": $AUTO_LOGIN,
  "tailscale": { "enable": $TAILSCALE },
  "extras": {$extras_json
  }
}
JSON

  cat > "$DIR/headless.conf" <<CONF
# How the headless skill reaches this machine. No secret belongs here:
# every *_REF value only names the credential-store entry that holds it.
ADDRESS=$ADDRESS
LOGIN=$LOGIN
PASSWORD_REF=$PASSWORD_REF
SSH_AGENT_PUBKEY=$conf_agent_pubkey
SSH_KEY_REF=$SSH_KEY_REF
SSH_PASSPHRASE_REF=$SSH_PASSPHRASE_REF
SSH_PUBKEY=$conf_pubkey
SSH_KEY=$conf_ssh_key
TAILSCALE_KEY_REF=$TAILSCALE_KEY_REF
TAILSCALE_LOGIN_SERVER=$TAILSCALE_LOGIN_SERVER
CONF

  if command -v git > /dev/null && git --version > /dev/null 2>&1; then
    [ -d "$DIR/.git" ] || git -C "$DIR" init -q
    git -C "$DIR" add -A
  fi
  echo "headless: config folder ready at $DIR"
}

# tailscale_join "$@": tailscale.sh's work, for each platform's entry
# point, after load_config. The caller sets TS (the tailscale command on the
# machine) and defines ts_check (stop unless the machine's settings turn
# Tailscale on) and ts_host (print the name to join with).
tailscale_join() {
  need_key
  ts_check
  # shellcheck disable=SC2016 # runs on the machine
  ts_state() { on "$TS"' status --json 2> /dev/null | sed -n "s/^[[:space:]]*\"BackendState\":[[:space:]]*\"\([A-Za-z]*\)\".*/\1/p" | head -n 1' || true; }
  ts_ip4() { on "$TS ip -4" | head -n 1; }

  if [ "${2-}" = --wait ]; then
    local start=$SECONDS
    while [ $((SECONDS - start)) -lt 600 ]; do
      [ "$(ts_state)" = Running ] && { say "Tailscale connected: $(ts_ip4)"; exit 0; }
      sleep 5
    done
    die "Tailscale is not connected after 10 minutes; run tailscale.sh again for a fresh link"
  fi
  if [ "$(ts_state)" = Running ]; then
    say "Tailscale already connected: $(ts_ip4)"
    exit 0
  fi

  NEED_TAILSCALE_KEY=1 with_secrets "$@"
  read_password
  local host server KEY
  host="$(ts_host)"
  [[ "$host" =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,62}$ ]] || die "invalid Tailscale hostname '$host'"
  copy_remote
  server="${TAILSCALE_LOGIN_SERVER:--}"
  if [ -n "$TAILSCALE_KEY_REF" ]; then
    KEY=""
    IFS= read -r KEY <&4 || true
    exec 4<&-
    [ -n "$KEY" ] || die "the store gave no Tailscale auth key for $TAILSCALE_KEY_REF"
    EXTRA_STDIN="$KEY" as_root "/usr/bin/env bash ~/.headless/remote/tailscale.sh key $host $server" || die "Tailscale did not join with the auth key"
    unset KEY PASSWORD
    [ "$(ts_state)" = Running ] || die "Tailscale did not connect"
    say "Tailscale connected: $(ts_ip4)"
  else
    as_root "/usr/bin/env bash ~/.headless/remote/tailscale.sh link $host $server" || die "Tailscale gave no sign-in link"
    unset PASSWORD
    say "open the link above and approve the machine, then run: tailscale.sh $CONFIG --wait"
  fi
}
