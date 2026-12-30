#!/usr/bin/env python3
"""Generate src/embedded_config.rs from RD_* environment variables.

All provided server/password values are XOR-obfuscated into the generated
module, so plain strings never appear in the compiled binary's static data.
The plaintext itself only exists inside the CI process and is never printed.

Environment variables (all optional - omitting everything produces a
"behaviour-only" module that injects nothing):

  RD_ID_SERVER             ID server host[:port]
  RD_RELAY_SERVER          relay server host[:port]
  RD_API_SERVER            API server URL
  RD_KEY                   server Ed25519 public key (base64)
  RD_PRESET_PASSWORD       unattended access password (plaintext; hashed here with a
                           random salt - the plaintext is never written anywhere)
  RD_RELEASE_REPO          "owner/repo" of the releases repository used by the
                           update checker (default: the repository running this
                           build - releases live in the same repo)
  RD_HIDE_NETWORK_UI       hide the whole Network settings tab   (default: true)
  RD_ALLOW_HIDE_CM         allow unattended hiding of the CM window (default: true)
  RD_WEBSOCKET_ID          full ws:// or wss:// address (with port/path) used as
                           the ID server while the client's "Use WebSocket"
                           switch is ON; bypasses upstream port rewriting
  RD_WEBSOCKET_RELAY       same idea for the relay server (optional)
  UPDATE_SIGNING_SEED_HEX  32-byte ed25519 seed in hex, shared with
                           sign_update_metadata.py; the public key derived
                           from it is compiled into the client so it trusts
                           its own update metadata. Missing or malformed seed
                           yields an all-zero key (fail-closed).

Usage: gen_embedded_config.py [output-path]   (default: src/embedded_config.rs)
"""
import base64
import hashlib
import os
import re
import secrets
import sys

XOR_KEY = 0x5A
UPDATE_SIGNING_KEY_ID = "2026-custom-ed25519-main"

# Ed25519 over the twisted Edwards curve -x^2 + y^2 = 1 + d*x^2*y^2, mod 2^255-19.
# Implemented in pure Python so the generator has no third-party dependency and
# produces the exact same public key as Ed25519PrivateKey.from_private_bytes()
# in scripts/sign_update_metadata.py.
_P = (1 << 255) - 19
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX2 = (_BY * _BY - 1) * pow(_D * _BY * _BY + 1, _P - 2, _P) % _P
_BX = pow(_BX2, (_P + 3) // 8, _P)
if (_BX * _BX - _BX2) % _P != 0:
    _BX = (_BX * pow(2, (_P - 1) // 4, _P)) % _P
if _BX % 2 != 0:
    _BX = _P - _BX


def _ed_add(p1, p2):
    x1, y1 = p1
    x2, y2 = p2
    k = _D * x1 * x2 * y1 * y2 % _P
    x3 = (x1 * y2 + x2 * y1) * pow(1 + k, _P - 2, _P) % _P
    y3 = (y1 * y2 + x1 * x2) * pow(1 - k, _P - 2, _P) % _P
    return x3, y3


def ed25519_public_key_from_seed(seed: bytes) -> bytes:
    h = bytearray(hashlib.sha512(seed).digest()[:32])
    h[0] &= 248
    h[31] &= 127
    h[31] |= 64
    scalar = int.from_bytes(h, "little")
    acc = (0, 1)
    point = (_BX, _BY)
    while scalar:
        if scalar & 1:
            acc = _ed_add(acc, point)
        point = _ed_add(point, point)
        scalar >>= 1
    y = acc[1].to_bytes(32, "little")
    return bytes([y[0] | ((acc[0] & 1) << 7)]) + y[1:]


# RFC 8032 section 7.1 test vector 1, guards against a broken curve constant.
assert ed25519_public_key_from_seed(
    bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
).hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"


def rust_str(value: str, pattern: str, what: str) -> str:
    """Emit a Rust string literal only after checking a strict character whitelist."""
    if not re.fullmatch(pattern, value):
        raise SystemExit(f"BUG: invalid characters in {what}; refusing to generate Rust code")
    return f'"{value}"'


def xor_arr(value: str) -> str:
    """Encode a string as the XOR-obfuscated byte array literal used by the module."""
    arr = [f"0x{b ^ XOR_KEY:02x}" for b in value.encode("utf-8")]
    lines = [", ".join(arr[i:i + 8]) for i in range(0, len(arr), 8)]
    return "&[" + (",\n          ".join(lines)) + "]"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def main() -> int:
    out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        "src", "embedded_config.rs")

    def env(name: str, default: str = "") -> str:
        return os.environ.get(name, default).strip()

    id_server = env("RD_ID_SERVER")
    relay_server = env("RD_RELAY_SERVER")
    api_server = env("RD_API_SERVER")
    key = env("RD_KEY")
    preset_password = env("RD_PRESET_PASSWORD")

    ws_id_server = env("RD_WEBSOCKET_ID")
    ws_relay_server = env("RD_WEBSOCKET_RELAY")

    # Update-check target: explicit secret wins; otherwise the repository
    # running this build (releases are published to the same repo).
    release_repo = env("RD_RELEASE_REPO") or env("GITHUB_REPOSITORY")

    hide_network_ui = env("RD_HIDE_NETWORK_UI", "true").lower() != "false"
    allow_hide_cm = env("RD_ALLOW_HIDE_CM", "true").lower() != "false"

    # --- locked server options --------------------------------------------
    entries = []
    n_ws = 0
    for k, v in (("custom-rendezvous-server", id_server),
                 ("relay-server", relay_server),
                 ("api-server", api_server),
                 ("key", key),
                 ("custom-rendezvous-server-ws", ws_id_server),
                 ("relay-server-ws", ws_relay_server)):
        if v:
            if k.endswith("-ws"):
                n_ws += 1
            entries.append(f'    (\n        "{k}",\n        {xor_arr(v)},\n    ),')
    if entries:
        server_section = (
            "// (option key, obfuscated value) - injected as locked overrides\n"
            "#[rustfmt::skip]\n"
            "const LOCKED_SERVER_OPTIONS: &[(&str, &[u8])] = &[\n"
            # Each entry already ends with its own trailing comma, so entries
            # are joined with bare newlines only.
            + "\n".join(entries) + "\n];")
    else:
        server_section = (
            "// No server values configured - nothing to inject.\n"
            "const LOCKED_SERVER_OPTIONS: &[(&str, &[u8])] = &[];")

    # --- UI gates ----------------------------------------------------------
    hidden_ui = []
    if hide_network_ui:
        hidden_ui += ["hide-network-settings",
                      "hide-server-settings",
                      "hide-websocket-settings"]
    if hidden_ui:
        ui_section = ('const HIDDEN_UI_OPTIONS: &[&str] = &[\n'
                      + "".join(f'    "{k}",\n' for k in hidden_ui)
                      + '];')
        ui_init = ('    for k in HIDDEN_UI_OPTIONS {\n'
                   '        builtin.insert(k.to_string(), "Y".to_string());\n'
                   '    }\n')
    else:
        ui_section = 'const HIDDEN_UI_OPTIONS: &[&str] = &[];'
        ui_init = ''

    # --- forced one-way policy ---------------------------------------------
    # Upstream connection.rs reads these via crate::get_builtin_option(), which
    # consults config::BUILTIN_SETTINGS (not HARD_SETTINGS / OVERWRITE_SETTINGS).
    # Writing them here locks controlled-end -> controller clipboard and file
    # transfers for every build; no client-side setting can disable them.
    one_way_section = ('const LOCKED_ONE_WAY_OPTIONS: &[(&str, &str)] = &[\n'
                       '    ("one-way-clipboard-redirection", "Y"),\n'
                       '    ("one-way-file-transfer", "Y"),\n'
                       '];')
    builtin_init = ('    let mut builtin = config::BUILTIN_SETTINGS.write().unwrap();\n'
                    + ui_init
                    + '    for (k, v) in LOCKED_ONE_WAY_OPTIONS {\n'
                    '        builtin.insert(k.to_string(), v.to_string());\n'
                    '    }\n')

    # --- preset password ---------------------------------------------------
    if preset_password:
        salt = secrets.token_urlsafe(24)
        digest = hashlib.sha256(
            (preset_password + salt).encode("utf-8")).digest()
        pw_storage = "00" + _b64(digest)
        pw_salt = salt
        pw_consts = (
            f'const PRESET_PASSWORD_STORAGE: &str = '
            f'{rust_str(pw_storage, r"00[A-Za-z0-9+/]+=*", "PRESET_PASSWORD_STORAGE")};\n'
            f'const PRESET_PASSWORD_SALT: &str = '
            f'{rust_str(pw_salt, r"[A-Za-z0-9_-]+", "PRESET_PASSWORD_SALT")};\n')
        pw_init = (
            '    let mut hard_settings = config::HARD_SETTINGS.write().unwrap();\n'
            '    hard_settings.insert(\n'
            '        "password".to_string(),\n'
            '        PRESET_PASSWORD_STORAGE.to_string(),\n'
            '    );\n'
            '    hard_settings.insert(\n'
            '        "salt".to_string(),\n'
            '        PRESET_PASSWORD_SALT.to_string(),\n'
            '    );\n')
    else:
        pw_consts = ""
        pw_init = ""

    # --- release repository and update signing trust -----------------------
    # GitHub owner/repo names are limited to alphanumerics, '.', '_' and '-'.
    repo_pattern = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
    if not re.fullmatch(repo_pattern + "/" + repo_pattern, release_repo):
        raise SystemExit(f"BUG: RD_RELEASE_REPO/GITHUB_REPOSITORY is not owner/repo: {release_repo!r}")
    release_owner, release_name = release_repo.split("/", 1)
    owner_lit = rust_str(release_owner, repo_pattern, "release owner")
    name_lit = rust_str(release_name, repo_pattern, "release name")

    seed_hex = env("UPDATE_SIGNING_SEED_HEX")
    if re.fullmatch(r"[0-9a-fA-F]{64}", seed_hex):
        public_key = list(ed25519_public_key_from_seed(bytes.fromhex(seed_hex)))
        signing_status = "derived"
    else:
        # fail-closed: an all-zero key cannot verify any signature.
        public_key = [0] * 32
        signing_status = "missing-or-invalid-seed"
    key_lines = [", ".join(f"0x{b:02x}" for b in public_key[i:i + 8])
                 for i in range(0, 32, 8)]
    signing_section = (
        'pub const UPDATE_SIGNING_KEY_ID: &str = "'
        + UPDATE_SIGNING_KEY_ID + '";\n'
        "#[rustfmt::skip]\n"
        "pub const UPDATE_SIGNING_PUBLIC_KEY: [u8; 32] = [\n    "
        + ",\n    ".join(key_lines) + ",\n];")

    module = f'''// GENERATED FILE - do not edit by hand.
// Produced by scripts/gen_embedded_config.py from CI configuration.
// Values are XOR-obfuscated at build time; see the generator for details.
use hbb_common::config;

pub const UPDATE_RELEASE_REPO_OWNER: &str = {owner_lit};
pub const UPDATE_RELEASE_REPO_NAME: &str = {name_lit};

{signing_section}

const OBFUSCATION_KEY: u8 = {XOR_KEY:#04x};

{server_section}

{ui_section}

{one_way_section}

const ALLOW_HIDE_CM: bool = {str(allow_hide_cm).lower()};

{pw_consts}fn deobfuscate(data: &[u8]) -> String {{
    String::from_utf8(data.iter().map(|b| b ^ OBFUSCATION_KEY).collect::<Vec<u8>>())
        .unwrap_or_default()
}}

/// Unattended-mode gate consumed by ipc.rs: the built-in switch disables the
/// feature outright, otherwise the explicit allow-hide-cm option decides.
pub fn unattended_hide_cm() -> bool {{
    ALLOW_HIDE_CM && hbb_common::config::option2bool(
        "allow-hide-cm",
        &hbb_common::config::Config::get_option("allow-hide-cm"),
    )
}}

pub fn init() {{
{builtin_init}{pw_init}    let mut settings = config::OVERWRITE_SETTINGS.write().unwrap();
    for (k, v) in LOCKED_SERVER_OPTIONS {{
        settings
            .entry(k.to_string())
            .or_insert_with(|| deobfuscate(v));
    }}
}}
'''

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(module)
    # Regression guards: a syntax error anywhere in the module makes rustc
    # drop EVERY symbol inside it, which surfaces as unrelated E0425 errors
    # at the call sites. Catch malformed literals here instead.
    if re.search(r"0x[0-9a-f]{2}[ \t]+0x", module):
        raise SystemExit("BUG: generated byte array lacks commas - aborting")
    if re.search(r",\s*,", module):
        raise SystemExit("BUG: generated code contains doubled commas - aborting")
    print(f"generated {out_path} "
          f"(server_entries={len(entries)}, ws_entries={n_ws}, hide_ui={hide_network_ui}, "
          f"allow_hide_cm={allow_hide_cm}, preset_password={bool(preset_password)}, "
          f"release_repo='{release_repo}', signing_key={signing_status})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
