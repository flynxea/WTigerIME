#!/usr/bin/env python3
"""WTigerIME cross-platform assembler & deployer (Python 3.9+ stdlib only)."""
import argparse
import hashlib
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import uuid
from urllib.error import URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "upstream.lock.json"
OVERLAY_DIR = ROOT / "overlay"
CACHE_DIR = ROOT / ".cache" / "upstreams"
MANIFEST_NAME = ".wtiger-managed.json"
USER_AGENT = "WTigerIME-Assembler/1.0"

TONE_MAP = str.maketrans({
    "ā": "a", "á": "a", "ǎ": "a", "à": "a",
    "ē": "e", "é": "e", "ě": "e", "è": "e",
    "ī": "i", "í": "i", "ǐ": "i", "ì": "i",
    "ō": "o", "ó": "o", "ǒ": "o", "ò": "o",
    "ū": "u", "ú": "u", "ǔ": "u", "ù": "u",
    "ǖ": "v", "ǘ": "v", "ǚ": "v", "ǜ": "v", "ü": "v",
    "ń": "n", "ň": "n", "ǹ": "n", "ḿ": "m",
})


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def http_get(url: str, timeout: int = 90) -> bytes:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read()


def apply_mirror(url: str, mirror: str) -> str:
    if not mirror:
        return url
    prefix = mirror.rstrip("/") + "/"
    if url.startswith("https://github.com/"):
        return prefix + url
    return url


def download_cached(url: str, filename: str, expected_sha256: str = "", mirror: str = "") -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / filename
    if cache_path.is_file():
        actual = sha256_file(cache_path)
        if not expected_sha256 or actual == expected_sha256:
            return cache_path
        print(f"[cache] {filename} SHA-256 mismatch, re-downloading...", flush=True)

    fetch_url = apply_mirror(url, mirror)
    print(f"[fetch] {fetch_url}", flush=True)
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as tmp:
        part = Path(tmp) / filename
        req = Request(fetch_url, headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=120) as src, part.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        actual = sha256_file(part)
        if expected_sha256 and actual != expected_sha256:
            raise ValueError(
                f"SHA-256 mismatch for {filename}: expected {expected_sha256}, got {actual}"
            )
        os.replace(part, cache_path)
    return cache_path


class GitHubAssetDigestParser(HTMLParser):
    def __init__(self, asset_name: str):
        super().__init__()
        self.asset_name = asset_name
        self.digest = None

    def handle_starttag(self, tag, attrs):
        if tag != "clipboard-copy":
            return
        d = dict(attrs)
        if d.get("aria-label") == f"Copy to clipboard digest for {self.asset_name}":
            val = d.get("value", "")
            if re.fullmatch(r"sha256:[0-9a-f]{64}", val):
                self.digest = val[7:]


def query_github_release(repo_url: str, asset_name: str, tag: str = "") -> tuple[str, str, str]:
    repo_path = urlsplit(repo_url).path.strip("/")
    endpoint = f"tags/{quote(tag, safe='')}" if tag else "latest"
    api_url = f"https://api.github.com/repos/{repo_path}/releases/{endpoint}"
    try:
        info = json.loads(http_get(api_url, timeout=30).decode("utf-8"))
        for asset in info.get("assets", []):
            if asset.get("name") == asset_name:
                digest = asset.get("digest") or ""
                sha = digest[7:] if re.fullmatch(r"sha256:[0-9a-f]{64}", digest) else ""
                return info["tag_name"], asset["browser_download_url"], sha
    except URLError:
        pass

    if not tag:
        req = Request(f"{repo_url}/releases/latest", method="HEAD", headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=60) as resp:
            prefix = f"{repo_url}/releases/tag/"
            if not resp.url.startswith(prefix):
                raise ValueError(f"无法解析 {repo_url} 的最新 release tag")
            tag = unquote(resp.url[len(prefix):])

    encoded = quote(tag, safe="")
    page_url = f"{repo_url}/releases/expanded_assets/{encoded}"
    parser = GitHubAssetDigestParser(asset_name)
    parser.feed(http_get(page_url, timeout=60).decode("utf-8", errors="ignore"))
    dl_url = f"{repo_url}/releases/download/{encoded}/{asset_name}"
    return tag, dl_url, parser.digest or ""


def query_github_head_commit(repo_url: str, branch: str = "master") -> str:
    repo_path = urlsplit(repo_url).path.strip("/")
    api_url = f"https://api.github.com/repos/{repo_path}/commits/{branch}"
    try:
        info = json.loads(http_get(api_url, timeout=30).decode("utf-8"))
        sha = info.get("sha", "")
        if re.fullmatch(r"[0-9a-f]{40}", sha):
            return sha
    except URLError:
        pass
    out = subprocess.check_output(["git", "ls-remote", repo_url, f"refs/heads/{branch}"], text=True)
    sha = out.strip().split()[0]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"无法解析 {repo_url} 分支 {branch} 的最新 commit")
    return sha


def update_lock(target_name: str, mirror: str = "") -> None:
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    targets = ["jidian", "wanxiang", "model"] if target_name == "all" else [target_name]

    if "jidian" in targets:
        repo = lock["jidian"]["repository"]
        commit = query_github_head_commit(repo, "master")
        url = f"{repo}/archive/{commit}.zip"
        cached = download_cached(url, f"jidian-{commit[:12]}.zip", "", mirror)
        lock["jidian"].update(commit=commit, url=url, sha256=sha256_file(cached))
        print(f"[lock] jidian -> {commit[:12]}")

    if "wanxiang" in targets:
        repo = lock["wanxiang"]["repository"]
        tag, url, sha = query_github_release(repo, "rime-wanxiang-base.zip")
        cached = download_cached(url, f"wanxiang-base-{tag}.zip", sha, mirror)
        lock["wanxiang"].update(tag=tag, url=url, sha256=sha or sha256_file(cached))
        print(f"[lock] wanxiang -> {tag}")

    if "model" in targets:
        repo = lock["model"]["repository"]
        fname = lock["model"]["filename"]
        tag, url, sha = query_github_release(repo, fname, lock["model"].get("tag", "LTS"))
        cached = download_cached(url, fname, sha, mirror)
        lock["model"].update(tag=tag, url=url, sha256=sha or sha256_file(cached))
        print(f"[lock] model -> {tag} ({lock['model']['sha256'][:12]})")

    LOCK_PATH.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def is_safe_relpath(name: str) -> bool:
    p = PurePosixPath(name)
    if p.is_absolute() or "\\" in name or ":" in name:
        return False
    for part in p.parts:
        if part in ("", ".", "..") or part.startswith("."):
            return False
    return True


def extract_jidian(zip_path: Path) -> dict[str, bytes]:
    wanted = {
        "wubi86_jidian.dict.yaml",
        "wubi86_jidian_extra.dict.yaml",
        "wubi86_jidian_extra_district.dict.yaml",
        "wubi86_jidian_user.dict.yaml",
        "wubi86_jidian_user_hamster.dict.yaml",
        "wubi86_jidian.ico",
    }
    files: dict[str, bytes] = {}
    with ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = PurePosixPath(info.filename).parts
            rel = "/".join(parts[1:]) if len(parts) > 1 and parts[0].startswith("rime-wubi86-jidian") else info.filename
            if not is_safe_relpath(rel):
                continue
            if rel == "LICENSE":
                files["licenses/jidian.txt"] = zf.read(info)
            elif rel in wanted:
                files[rel] = zf.read(info)
    if "wubi86_jidian.dict.yaml" not in files:
        raise ValueError("极点五笔压缩包缺少 wubi86_jidian.dict.yaml")
    return files


def extract_wanxiang(zip_path: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            if not is_safe_relpath(name):
                continue
            p = PurePosixPath(name)
            if name.endswith(".custom.yaml"):
                continue
            at_root = len(p.parts) == 1
            root_ok = at_root and name.endswith(".yaml") and (
                name.startswith("wanxiang")
                or name in {"default.yaml", "weasel.yaml", "custom_phrase.dict.yaml"}
            )
            dir_ok = p.parts[0] in {"dicts", "lua", "opencc"}
            if root_ok or dir_ok:
                files[name] = zf.read(info)
            elif at_root and name == "LICENSE":
                files["licenses/wanxiang.txt"] = zf.read(info)
    for req in ("wanxiang.schema.yaml", "wanxiang.dict.yaml", "dicts/zi.dict.yaml"):
        if req not in files:
            raise ValueError(f"万象 Base 压缩包缺少 {req}")
    return files


def is_hanzi_char(ch: str) -> bool:
    cp = ord(ch)
    return (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF) or (0x20000 <= cp <= 0x2EBEF)


def parse_wubi_full_codes(dict_bytes: bytes) -> dict[str, str]:
    """Extract canonical full code (stem if present, else longest <=4 alpha code) for each single Hanzi."""
    stem_map: dict[str, str] = {}
    longest_map: dict[str, str] = {}
    in_body = False
    for line in dict_bytes.decode("utf-8-sig").splitlines():
        if not in_body:
            if line.strip() == "...":
                in_body = True
            continue
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        text, code = parts[0], parts[1].strip()
        if len(text) != 1 or not is_hanzi_char(text):
            continue
        if len(parts) >= 4:
            stem = parts[3].strip()
            if re.fullmatch(r"[a-z]{1,4}", stem) and text not in stem_map:
                stem_map[text] = stem
        if re.fullmatch(r"[a-z]{1,4}", code):
            prev = longest_map.get(text)
            if prev is None or len(code) > len(prev):
                longest_map[text] = code
    result = dict(longest_map)
    result.update(stem_map)
    return result


def parse_wanxiang_top_pinyin(zi_bytes: bytes) -> dict[str, str]:
    """Extract highest-weight toned pinyin reading for each Hanzi from Wanxiang dicts/zi.dict.yaml."""
    best: dict[str, tuple[int, str]] = {}
    in_body = False
    for line in zi_bytes.decode("utf-8-sig").splitlines():
        if not in_body:
            if line.strip() == "...":
                in_body = True
            continue
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        text, reading = parts[0], parts[1].strip()
        if len(text) != 1 or not is_hanzi_char(text) or not reading:
            continue
        weight = int(parts[2]) if len(parts) >= 3 and parts[2].strip().isdigit() else 0
        prev = best.get(text)
        if prev is None or weight > prev[0]:
            best[text] = (weight, reading)
    return {ch: val[1] for ch, val in best.items()}


def encode_wubi86_phrase(word: str, wubi_full: dict[str, str]) -> str | None:
    n = len(word)
    if n == 1:
        return wubi_full.get(word)
    if n < 2:
        return None
    codes = [wubi_full.get(ch) for ch in word]
    if any(not c for c in codes):
        return None
    if n == 2:
        if len(codes[0]) < 2 or len(codes[1]) < 2:
            return None
        return codes[0][:2] + codes[1][:2]
    if n == 3:
        if len(codes[2]) < 2:
            return None
        return codes[0][0] + codes[1][0] + codes[2][:2]
    return codes[0][0] + codes[1][0] + codes[2][0] + codes[-1][0]


def strip_tones(pinyin: str) -> str:
    s = unicodedata.normalize("NFC", pinyin).lower().translate(TONE_MAP)
    return re.sub(r"[^a-z]", "", s)


def encode_wanxiang_phrase(word: str, pinyin_top: dict[str, str]) -> str | None:
    syllables = [pinyin_top.get(ch) for ch in word]
    if any(not s for s in syllables):
        return None
    return " ".join(syllables)


def lua_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def render_char_tables_lua(
    wubi_full: dict[str, str],
    pinyin_top: dict[str, str],
    private_wubi: dict[str, str],
    pinyin_syllables: set[str],
    shortcut_codes: set[str],
    drop_rules: dict[str, set[str]],
) -> bytes:
    prefixes: set[str] = set()
    for s in pinyin_syllables:
        for i in range(1, len(s) + 1):
            prefixes.add(s[:i])

    shortcut_prefixes: set[str] = set()
    for sc in shortcut_codes:
        if sc.isascii() and sc.isalpha() and sc.islower():
            for i in range(1, len(sc) + 1):
                shortcut_prefixes.add(sc[:i])

    lines = [
        "-- Auto-generated by WTigerIME/scripts/assemble.py — DO NOT EDIT MANUALLY",
        "return {",
        "  wubi_full = {",
    ]
    for ch, code in sorted(wubi_full.items()):
        lines.append(f'    ["{lua_escape(ch)}"] = "{code}",')
    lines.append("  },")
    lines.append("  pinyin_top = {")
    for ch, py in sorted(pinyin_top.items()):
        lines.append(f'    ["{lua_escape(ch)}"] = "{lua_escape(py)}",')
    lines.append("  },")
    lines.append("  private_wubi = {")
    for word, code in sorted(private_wubi.items()):
        lines.append(f'    ["{lua_escape(word)}"] = "{code}",')
    lines.append("  },")
    lines.append("  pinyin_syllables = {")
    for s in sorted(pinyin_syllables):
        lines.append(f'    ["{s}"] = true,')
    lines.append("  },")
    lines.append("  pinyin_prefixes = {")
    for p in sorted(prefixes):
        lines.append(f'    ["{p}"] = true,')
    lines.append("  },")
    lines.append("  shortcut_prefixes = {")
    for p in sorted(shortcut_prefixes):
        lines.append(f'    ["{p}"] = true,')
    lines.append("  },")
    for key in ("drop_global", "drop_code", "demote_global", "demote_code"):
        lines.append(f"  {key} = {{")
        for item in sorted(drop_rules.get(key, set())):
            lines.append(f'    ["{lua_escape(item)}"] = true,')
        lines.append("  },")
    lines.append("}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse_drop_rules(private_repo: Path) -> dict[str, set[str]]:
    rules: dict[str, set[str]] = {
        "drop_global": set(),
        "drop_code": set(),
        "demote_global": set(),
        "demote_code": set(),
    }
    drop_file = private_repo / "dicts" / "drop.txt"
    if not drop_file.is_file():
        return rules
    for raw in drop_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in raw.split("\t") if p.strip() != ""]
        word = parts[0]
        if len(parts) == 1:
            rules["drop_global"].add(word)
        elif len(parts) == 2:
            if parts[1].lower() == "demote":
                rules["demote_global"].add(word)
            else:
                rules["drop_code"].add(f"{parts[1]}\t{word}")
        else:
            mode = parts[2].lower()
            if mode == "demote":
                rules["demote_code"].add(f"{parts[1]}\t{word}")
            else:
                rules["drop_code"].add(f"{parts[1]}\t{word}")
    return rules


def generate_backtick_symbols_yaml(wanxiang_symbols_bytes: bytes) -> bytes:
    """Convert wanxiang_symbols.yaml '/xxx' symbol keys to '`xxx' so '/' stays direct-commit for paths."""
    out = [
        "# Auto-generated by WTigerIME/scripts/assemble.py from wanxiang_symbols.yaml",
        "# encoding: utf-8",
        "symbols:",
    ]
    in_symbols = False
    in_inner = False
    key_pat = re.compile(r"^    '/([0-9A-Za-z]+)':(.*)$")
    for line in wanxiang_symbols_bytes.decode("utf-8-sig").splitlines():
        if not in_symbols:
            if line == "symbols:":
                in_symbols = True
            continue
        if not in_inner:
            if line == "  symbols:":
                in_inner = True
            continue
        if line and not line.startswith(" ") and not line.startswith("#"):
            break
        m = key_pat.match(line)
        if m:
            out.append(f"  '`{m.group(1)}':{m.group(2)}")
    return ("\n".join(out) + "\n").encode("utf-8")


def parse_valid_pinyin_syllables(zi_bytes: bytes) -> set[str]:
    syls: set[str] = set()
    in_body = False
    for line in zi_bytes.decode("utf-8-sig").splitlines():
        if not in_body:
            if line.strip() == "...":
                in_body = True
            continue
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        s = strip_tones(parts[1].strip())
        if s:
            syls.add(s)
            if s in ("nve", "lve"):
                syls.add(s.replace("v", "u"))
    syls.discard("m")
    syls.discard("n")
    return syls


def build_private_tables(
    private_repo: Path,
    wubi_full: dict[str, str],
    pinyin_top: dict[str, str],
) -> tuple[bytes, bytes, bytes, dict[str, str], list[str], set[str]]:
    dicts_dir = private_repo / "dicts"
    words_file = dicts_dir / "words.txt"
    shortcuts_file = dicts_dir / "shortcuts.txt"

    wubi_rows = [
        "# Rime table",
        "# coding: utf-8",
        "#@/db_name\twtiger_private_wubi",
        "#@/db_type\ttabledb",
    ]
    pinyin_rows = [
        "# Rime table",
        "# coding: utf-8",
        "#@/db_name\twtiger_private_pinyin",
        "#@/db_type\ttabledb",
    ]
    cyime_rows: list[str] = []
    private_wubi_map: dict[str, str] = {}
    shortcut_codes: set[str] = set()

    if words_file.is_file():
        for raw in words_file.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in raw.split("\t") if p.strip() != ""]
            word = parts[0]
            custom_py = None
            weight = "1000"
            if len(parts) == 2:
                if parts[1].isdigit():
                    weight = parts[1]
                else:
                    custom_py = parts[1]
            elif len(parts) >= 3:
                custom_py = parts[1]
                weight = parts[2] if parts[2].isdigit() else "1000"

            wb = encode_wubi86_phrase(word, wubi_full)
            if wb:
                wubi_rows.append(f"{word}\t{wb}\t{weight}")
                private_wubi_map[word] = wb

            toned_py = custom_py or encode_wanxiang_phrase(word, pinyin_top)
            if toned_py:
                toneless = strip_tones(toned_py)
                if toneless:
                    pinyin_rows.append(f"{word}\t{toneless}\t{weight}")
                cyime_rows.append(f"{word}\t{toned_py}\t{weight}")

    shortcut_rows = [
        "# Rime table",
        "# coding: utf-8",
        "#@/db_name\twtiger_private_shortcuts",
        "#@/db_type\ttabledb",
    ]
    if shortcuts_file.is_file():
        for raw in shortcuts_file.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = raw.split("\t")
            if len(parts) >= 2:
                text = parts[0].strip()
                code = parts[1].strip()
                weight = parts[2].strip() if len(parts) >= 3 and parts[2].strip().isdigit() else "1000"
                if text and code:
                    shortcut_rows.append(f"{text}\t{code}\t{weight}")
                    shortcut_codes.add(code)
                    cyime_rows.append(f"{text}\t{code}\t{weight}")

    return (
        ("\n".join(wubi_rows) + "\n").encode("utf-8"),
        ("\n".join(pinyin_rows) + "\n").encode("utf-8"),
        ("\n".join(shortcut_rows) + "\n").encode("utf-8"),
        private_wubi_map,
        cyime_rows,
        shortcut_codes,
    )


def default_rime_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Rime"
    if os.name == "nt":
        return Path(os.environ["APPDATA"]) / "Rime"
    return Path.home() / ".local" / "share" / "fcitx5" / "rime"


def configure_installation_sync(rime_dir: Path, private_repo: Path, device_id: str | None) -> None:
    inst = rime_dir / "installation.yaml"
    content = inst.read_text(encoding="utf-8-sig") if inst.exists() else ""
    existing_match = re.search(r"^installation_id:[^\n]*", content, re.MULTILINE)
    if device_id:
        new_id_line = f'installation_id: "{device_id}"'
        if existing_match:
            content = re.sub(r"^installation_id:[^\n]*", lambda _: new_id_line, content, flags=re.MULTILINE)
        else:
            content = content.rstrip("\n") + "\n" + new_id_line + "\n"
    elif not existing_match:
        fallback_id = "macbook" if sys.platform == "darwin" else ("windows" if os.name == "nt" else str(uuid.uuid4())[:8])
        content = content.rstrip("\n") + f'\ninstallation_id: "{fallback_id}"\n'

    sync_dir = (private_repo.expanduser().resolve() / "sync")
    sync_dir.mkdir(parents=True, exist_ok=True)
    for key, val in (
        ("sync_dir", json.dumps(sync_dir.as_posix(), ensure_ascii=False)),
        ("backup_config_files", "false"),
    ):
        line = f"{key}: {val}"
        pattern = rf"^{key}:[^\n]*"
        if re.search(pattern, content, re.MULTILINE):
            content = re.sub(pattern, lambda _: line, content, flags=re.MULTILINE)
        else:
            content = content.rstrip("\n") + "\n" + line + "\n"

    inst.write_text(content.lstrip("\n"), encoding="utf-8")
    print(f"[sync] Configured {inst} -> sync_dir={sync_dir.as_posix()}, backup_config_files=false")


def write_managed_target(
    target_dir: Path,
    files: dict[str, bytes],
    symlink_sources: dict[str, Path],
    model_cache_path: Path | None,
) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = target_dir / MANIFEST_NAME
    prev_managed: set[str] = set()
    if manifest_path.is_file():
        try:
            prev_managed = set(json.loads(manifest_path.read_text(encoding="utf-8")).get("files", []))
        except Exception:
            prev_managed = set()

    new_managed = set(files.keys()) | set(symlink_sources.keys())
    if model_cache_path is not None:
        new_managed.add(model_cache_path.name)

    # Remove stale files that were previously managed by WTigerIME
    for stale in sorted(prev_managed - new_managed):
        p = target_dir / stale
        if p.is_symlink() or p.is_file():
            p.unlink()

    # Write regular assembled files
    for rel, data in sorted(files.items()):
        dest = target_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink():
            dest.unlink()
        if dest.is_file() and dest.read_bytes() == data:
            continue
        dest.write_bytes(data)

    # Create single-file symlinks for overlay files when --link-overlay is active
    for rel, src in sorted(symlink_sources.items()):
        dest = target_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink():
            if dest.resolve() == src.resolve():
                continue
            dest.unlink()
        elif dest.exists():
            dest.unlink()
        dest.symlink_to(src)

    # Place grammar model (hardlink if same filesystem, else copy)
    if model_cache_path is not None:
        dest = target_dir / model_cache_path.name
        if not (dest.is_file() and dest.stat().st_size == model_cache_path.stat().st_size):
            if dest.is_symlink() or dest.exists():
                dest.unlink()
            try:
                os.link(model_cache_path, dest)
            except OSError:
                shutil.copy2(model_cache_path, dest)

    manifest_path.write_text(
        json.dumps({"files": sorted(new_managed)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def pack_zip(output: Path, files: dict[str, bytes], extra_file: Path | None = None) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        draft = Path(tmp) / output.name
        with ZipFile(draft, "w", compression=ZIP_DEFLATED, compresslevel=6) as zf:
            for rel, data in sorted(files.items()):
                zf.writestr(rel, data)
            if extra_file is not None and extra_file.is_file():
                zf.write(extra_file, extra_file.name)
        os.replace(draft, output)
    print(f"[pack] Built {output} ({output.stat().st_size / (1024 * 1024):.1f} MiB)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update-lock", choices=["jidian", "wanxiang", "model", "all"],
                        help="拉取最新上游版本并更新 upstream.lock.json")
    parser.add_argument("--target", type=Path, help="装配输出目录（默认 dist/desktop）")
    parser.add_argument("--deploy", action="store_true", help="直接部署到当前系统的 Rime 用户目录")
    parser.add_argument("--private-repo", type=Path, help="私有词库仓库路径（例如 ~/MyDicts）")
    parser.add_argument("--configure-sync", action="store_true", help="配置 installation.yaml 的 sync_dir 与 device_id")
    parser.add_argument("--device-id", type=str, help="可选：写入 installation.yaml 的可读设备 ID（如 macbook / windows）")
    parser.add_argument("--link-overlay", action="store_true", help="将 overlay/ 个人配置文件以单文件软链方式映射到目标目录（仅 macOS/Linux）")
    parser.add_argument("--platform", choices=["auto", "macos", "windows"], default="auto",
                        help="目标平台配置（控制 wtiger_platform.yaml 中英切换策略，默认 auto 自动识别）")
    parser.add_argument("--skip-model", action="store_true", help="跳过 364MB 语法模型下载与复制（用于轻量 CI）")
    parser.add_argument("--pack-desktop", type=Path, help="额外打包桌面开箱即用 Release ZIP")
    parser.add_argument("--pack-cyime", type=Path, help="额外打包 Android CyIME 导入 ZIP")
    parser.add_argument("--include-model-in-zip", action="store_true", help="打包 ZIP 时一并内置语法模型")
    parser.add_argument("--mirror", type=str, default="", help="可选 GitHub 镜像前缀")
    args = parser.parse_args()

    if args.update_lock:
        update_lock(args.update_lock, args.mirror)
        if not (args.deploy or args.target or args.pack_desktop or args.pack_cyime):
            return

    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))

    # 1. Fetch & verify cached upstreams
    jd = lock["jidian"]
    jd_zip = download_cached(jd["url"], f"jidian-{jd['commit'][:12]}.zip", jd.get("sha256", ""), args.mirror)
    wx = lock["wanxiang"]
    wx_zip = download_cached(wx["url"], f"wanxiang-base-{wx['tag']}.zip", wx.get("sha256", ""), args.mirror)

    model_path: Path | None = None
    if not args.skip_model:
        md = lock["model"]
        model_path = download_cached(md["url"], md["filename"], md.get("sha256", ""), args.mirror)

    # 2. Assemble upstream files (whitelist only)
    assembled: dict[str, bytes] = {}
    assembled.update(extract_wanxiang(wx_zip))
    assembled.update(extract_jidian(jd_zip))

    # 3. Build character lookup tables from upstream dicts
    wubi_full = parse_wubi_full_codes(assembled["wubi86_jidian.dict.yaml"])
    pinyin_top = parse_wanxiang_top_pinyin(assembled["dicts/zi.dict.yaml"])
    pinyin_syllables = parse_valid_pinyin_syllables(assembled["dicts/zi.dict.yaml"])
    print(f"[tables] Parsed {len(wubi_full)} Wubi86 chars, {len(pinyin_top)} Wanxiang Hanzi readings, {len(pinyin_syllables)} syllables")

    # 4. Apply overlay/ files (either copied or single-file symlinked)
    platform = args.platform
    if platform == "auto":
        platform = "windows" if os.name == "nt" else "macos"
    platform_src = OVERLAY_DIR / "platform" / f"{platform}.yaml"
    if not platform_src.is_file():
        raise ValueError(f"缺少平台配置文件 {platform_src}")

    symlink_sources: dict[str, Path] = {}
    use_symlinks = args.link_overlay and os.name != "nt"
    overlay_files: dict[str, bytes] = {}
    for src in sorted(OVERLAY_DIR.rglob("*")):
        if not src.is_file() or src.name == ".DS_Store":
            continue
        rel = src.relative_to(OVERLAY_DIR).as_posix()
        if rel.startswith("platform/"):
            continue
        overlay_files[rel] = src.read_bytes()
        if use_symlinks and rel not in {"wtiger_private_wubi.txt", "wtiger_private_pinyin.txt", "wtiger_private_shortcuts.txt"}:
            symlink_sources[rel] = src.resolve()

    overlay_files["wtiger_platform.yaml"] = platform_src.read_bytes()
    if use_symlinks:
        symlink_sources["wtiger_platform.yaml"] = platform_src.resolve()

    assembled.update(overlay_files)

    # 5. Merge private repo unified wordlist, shortcuts & drop/demote rules if provided
    private_wubi_map: dict[str, str] = {}
    cyime_private_rows: list[str] = []
    shortcut_codes: set[str] = set()
    drop_rules: dict[str, set[str]] = {}
    if args.private_repo:
        priv = args.private_repo.expanduser().resolve()
        wb_txt, py_txt, sc_txt, private_wubi_map, cyime_private_rows, shortcut_codes = build_private_tables(
            priv, wubi_full, pinyin_top
        )
        drop_rules = parse_drop_rules(priv)
        assembled["wtiger_private_wubi.txt"] = wb_txt
        assembled["wtiger_private_pinyin.txt"] = py_txt
        assembled["wtiger_private_shortcuts.txt"] = sc_txt
        drop_cnt = sum(len(v) for v in drop_rules.values())
        print(
            f"[private] Encoded {len(private_wubi_map)} words, {len(shortcut_codes)} shortcut codes, "
            f"{drop_cnt} drop/demote rules from {priv}"
        )

    # 6. Generate lua/wtiger/char_tables.lua & wtiger_symbols.yaml (`-prefixed symbols)
    assembled["lua/wtiger/char_tables.lua"] = render_char_tables_lua(
        wubi_full, pinyin_top, private_wubi_map, pinyin_syllables, shortcut_codes, drop_rules
    )
    if "wanxiang_symbols.yaml" in assembled:
        assembled["wtiger_symbols.yaml"] = generate_backtick_symbols_yaml(assembled["wanxiang_symbols.yaml"])

    # 7. Write target directory if requested (or default dist/desktop)
    target_dir = default_rime_dir() if args.deploy else (args.target or (ROOT / "dist" / "desktop"))
    if args.deploy or args.target or (not args.pack_desktop and not args.pack_cyime):
        # Remove symlinked keys from bytes dict so write_managed_target creates symlinks instead
        regular_files = {k: v for k, v in assembled.items() if k not in symlink_sources}
        write_managed_target(target_dir, regular_files, symlink_sources, model_path)
        print(f"[done] Assembled {len(regular_files)} files + {len(symlink_sources)} symlinks -> {target_dir}")
        if args.configure_sync and args.private_repo:
            configure_installation_sync(target_dir, args.private_repo, args.device_id)

    # 8. Optional ZIP packaging (Desktop & CyIME Android)
    if args.pack_desktop:
        pack_zip(args.pack_desktop, assembled, model_path if args.include_model_in_zip else None)

    if args.pack_cyime:
        cyime_files: dict[str, bytes] = {}
        for rel, data in assembled.items():
            if rel in {"squirrel.custom.yaml", "weasel.custom.yaml", "default.custom.yaml", "wtiger_platform.yaml", "wtiger_symbols.yaml"}:
                continue
            if rel.startswith(("wubi86_jidian", "wtiger_wubi_pinyin", "lua/wtiger/")):
                continue
            cyime_files[rel] = data
        # Inject private words into custom_phrase.dict.yaml for CyIME if present
        if cyime_private_rows and "custom_phrase.dict.yaml" in cyime_files:
            base_cp = cyime_files["custom_phrase.dict.yaml"].rstrip(b"\r\n") + b"\n"
            cyime_files["custom_phrase.dict.yaml"] = base_cp + ("\n".join(cyime_private_rows) + "\n").encode("utf-8")
        pack_zip(args.pack_cyime, cyime_files, model_path if args.include_model_in_zip else None)


if __name__ == "__main__":
    main()
