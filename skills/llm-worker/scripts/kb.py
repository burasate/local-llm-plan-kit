"""Reusable probe knowledge base and shared snippet bank. Standard library only.

Stores verified environment/API findings across projects in <ledger_dir>:
  probes.jsonl                 machine-readable verified knowledge cards (upserted by topic/key/os)
  kb.md                        human-readable summary grouped by topic
  snippets/<topic>/<key>.<ext> reusable helper scripts sanitized of private paths and secrets
"""
import ast
import json
import os
import re
import secrets
import sys
from datetime import datetime
from pathlib import Path

SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
EXT_RE = re.compile(r"^[a-z0-9]{1,8}$")
SECRET_RE = re.compile(
    r"(?:api[_-]?key|secret|password|passwd|bearer|access[_-]?token|auth[_-]?token)"
    r"\s*[:=]\s*['\"]?[A-Za-z0-9_\-\.]{12,}"
    r"|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}",
    re.I,
)


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temp, path)


def normalize_slug(value, label="name"):
    clean = re.sub(r"[\s\.]+", "-", str(value or "").strip().casefold())
    if not SLUG.fullmatch(clean):
        raise ValueError(f"invalid {label} '{value}': use 1-48 lowercase letters, digits, '-' or '_'")
    return clean


def normalize_ext(ext):
    clean = str(ext or "py").strip().lstrip(".").casefold()
    if not EXT_RE.fullmatch(clean):
        raise ValueError(f"invalid snippet extension '{ext}'")
    return clean


def sanitize_text(text, project_root=None):
    """Redact local project/home paths and refuse obvious secrets before writing to shared KB."""
    raw = str(text or "")
    if not raw:
        return ""
    if SECRET_RE.search(raw):
        raise ValueError("refusing to store text containing a secret or token in shared KB")
    replacements = []
    if project_root:
        proj = Path(project_root).resolve()
        replacements.append((proj, "<PROJECT>"))
    try:
        replacements.append((Path.home().resolve(), "<HOME>"))
    except OSError:
        pass
    out = raw
    for folder, placeholder in replacements:
        for variant in {str(folder), folder.as_posix(), str(folder).replace("/", "\\")}:
            if len(variant) > 3:
                out = re.sub(re.escape(variant), placeholder, out, flags=re.I)
    return out


def load_cards(shared_folder):
    path = Path(shared_folder) / "probes.jsonl"
    cards = []
    if not path.is_file():
        return cards
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("topic") and item.get("key") and item.get("fact"):
            cards.append(item)
    return cards


def render_markdown(cards):
    lines = ["# Reusable Probe Knowledge Base", ""]
    if not cards:
        lines.append("No verified probes recorded yet.")
        return "\n".join(lines) + "\n"
    by_topic = {}
    for card in cards:
        by_topic.setdefault(card["topic"], []).append(card)
    for topic in sorted(by_topic):
        lines.append(f"## {topic}")
        lines.append("")
        for card in sorted(by_topic[topic], key=lambda c: (c["key"], c.get("os", ""))):
            ver = f" ({card['tool_version']})" if card.get("tool_version") else ""
            snip = f" · snippet: `{card['snippet']}`" if card.get("snippet") else ""
            reused = card.get("reuse_count", 0)
            lines.append(f"- **`{card['key']}`** [{card.get('os', 'any')}]{ver} — {card['fact']}")
            if card.get("gotcha"):
                lines.append(f"  - Gotcha: {card['gotcha']}")
            if card.get("verify_cmd"):
                lines.append(f"  - Verify: `{card['verify_cmd']}`")
            lines.append(f"  - Reused: {reused}x{snip}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def save_cards(shared_folder, cards):
    shared_folder = Path(shared_folder)
    body = "".join(json.dumps(card, ensure_ascii=False) + "\n" for card in cards)
    write_atomic(shared_folder / "probes.jsonl", body)
    write_atomic(shared_folder / "kb.md", render_markdown(cards))


def upsert_card(
    shared_folder,
    *,
    topic,
    key,
    fact,
    gotcha="",
    verify_cmd="",
    tool_version="",
    target_os=None,
    verified=True,
    kind="fact",
    snippet_code=None,
    ext="py",
    project_root=None,
    manager_model="",
):
    if not verified:
        raise ValueError("shared KB accepts only verified probe findings")
    shared_folder = Path(shared_folder).resolve()
    topic_slug = normalize_slug(topic, "topic")
    key_slug = normalize_slug(key, "key")
    os_tag = "any" if str(target_os or "").strip().casefold() == "any" else normalize_slug(target_os or sys.platform, "os")
    clean_fact = " ".join(sanitize_text(fact, project_root).split())
    if not clean_fact:
        raise ValueError("probe fact cannot be empty")
    clean_gotcha = " ".join(sanitize_text(gotcha, project_root).split())
    clean_cmd = " ".join(sanitize_text(verify_cmd, project_root).split())
    clean_ver = " ".join(sanitize_text(tool_version, project_root).split())

    rel_snippet = ""
    if snippet_code is not None and str(snippet_code).strip():
        clean_ext = normalize_ext(ext)
        clean_code = sanitize_text(snippet_code, project_root).replace("\r\n", "\n").rstrip() + "\n"
        if clean_ext == "py":
            try:
                ast.parse(clean_code, filename=f"{topic_slug}/{key_slug}.py")
            except SyntaxError as exc:
                raise ValueError(f"shared Python snippet has syntax error: {exc}") from exc
        rel_snippet = f"snippets/{topic_slug}/{key_slug}.{clean_ext}"
        dest = (shared_folder / rel_snippet).resolve()
        if not dest.is_relative_to(shared_folder):
            raise ValueError("snippet path escapes shared KB folder")
        write_atomic(dest, clean_code)

    cards = load_cards(shared_folder)
    identity = (topic_slug, key_slug, os_tag)
    kept = []
    reuse_count = 0
    prev_snippet = ""
    for item in cards:
        if (item.get("topic"), item.get("key"), item.get("os")) == identity:
            reuse_count = int(item.get("reuse_count", 0))
            prev_snippet = item.get("snippet", "")
        else:
            kept.append(item)
    if not rel_snippet and prev_snippet and (shared_folder / prev_snippet).is_file():
        rel_snippet = prev_snippet

    card = {
        "v": 1,
        "topic": topic_slug,
        "key": key_slug,
        "os": os_tag,
        "kind": kind,
        "tool_version": clean_ver,
        "fact": clean_fact,
        "gotcha": clean_gotcha,
        "verify_cmd": clean_cmd,
        "snippet": rel_snippet,
        "verified": True,
        "reuse_count": reuse_count,
        "manager_model": str(manager_model or ""),
        "updated_at": stamp(),
    }
    kept.append(card)
    save_cards(shared_folder, kept)
    return card


def search_cards(shared_folder, query="", topic="", current_os=sys.platform, limit=5, bump_reuse=False):
    shared_folder = Path(shared_folder).resolve()
    cards = load_cards(shared_folder)
    topic_filter = normalize_slug(topic, "topic") if str(topic or "").strip() else ""
    tokens = [tok.casefold() for tok in str(query or "").split() if tok.strip()]
    os_norm = str(current_os or sys.platform).casefold()

    scored = []
    for idx, card in enumerate(cards):
        if topic_filter and card.get("topic") != topic_filter:
            continue
        card_os = str(card.get("os", "any")).casefold()
        if os_norm != "*" and card_os not in (os_norm, "any") and card_os not in tokens:
            continue
        haystack = " ".join(
            str(card.get(k, "")) for k in ("topic", "key", "tool_version", "fact", "gotcha")
        ).casefold()
        if not all(tok in haystack for tok in tokens):
            continue
        exact_hit = sum(tok == card.get("topic") or tok == card.get("key") for tok in tokens)
        os_rank = 2 if card_os == os_norm else 1 if card_os == "any" else 0
        rank = (exact_hit, os_rank, bool(card.get("snippet")), int(card.get("reuse_count", 0)), card.get("updated_at", ""))
        scored.append((rank, idx, card))

    scored.sort(key=lambda item: item[0], reverse=True)
    chosen = scored[: max(1, int(limit))]
    if bump_reuse and chosen:
        picked_idx = {idx for _, idx, _ in chosen}
        for idx in picked_idx:
            cards[idx]["reuse_count"] = int(cards[idx].get("reuse_count", 0)) + 1
        save_cards(shared_folder, cards)
    return [cards[idx] for _, idx, _ in chosen]


def export_snippet(shared_folder, ref, dest_path, allowed_root=None, current_os=sys.platform):
    shared_folder = Path(shared_folder).resolve()
    parts = [p for p in str(ref or "").replace("\\", "/").strip("/").split("/") if p]
    if len(parts) != 2:
        raise ValueError(f"snippet reference '{ref}' must be '<topic>/<key>'")
    topic_slug = normalize_slug(parts[0], "topic")
    key_slug = normalize_slug(parts[1], "key")
    cards = load_cards(shared_folder)
    os_norm = str(current_os or sys.platform).casefold()
    candidates = [
        (2 if c.get("os") == os_norm else 1 if c.get("os") == "any" else 0, idx, c)
        for idx, c in enumerate(cards)
        if c.get("topic") == topic_slug and c.get("key") == key_slug and c.get("snippet")
    ]
    if not candidates:
        raise ValueError(f"no shared snippet found for '{topic_slug}/{key_slug}'")
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, idx, card = candidates[0]
    src = (shared_folder / card["snippet"]).resolve()
    if not src.is_relative_to(shared_folder) or not src.is_file():
        raise ValueError(f"shared snippet file is missing: {card['snippet']}")

    dest = Path(dest_path).resolve()
    if allowed_root is not None:
        root = Path(allowed_root).resolve()
        if not dest.is_relative_to(root):
            raise ValueError(f"destination '{dest}' is outside project root '{root}'")
    write_atomic(dest, src.read_text(encoding="utf-8"))
    cards[idx]["reuse_count"] = int(cards[idx].get("reuse_count", 0)) + 1
    save_cards(shared_folder, cards)
    return cards[idx], dest


def topic_summary(shared_folder):
    cards = load_cards(shared_folder)
    if not cards:
        return ""
    counts = {}
    snippets = 0
    for card in cards:
        counts[card["topic"]] = counts.get(card["topic"], 0) + 1
        if card.get("snippet") and (Path(shared_folder) / card["snippet"]).is_file():
            snippets += 1
    topics = ", ".join(f"{name} ({counts[name]})" for name in sorted(counts))
    return (
        f"- Reusable probe KB: {len(cards)} verified fact(s), {snippets} shared snippet(s) "
        f"[{topics}]. Search before probing: `probe search <topic>`."
    )
