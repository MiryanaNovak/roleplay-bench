"""Resolve a file-based experiment into an ordinary, immutable RPBench manifest."""
from pathlib import Path
import yaml


def read_mapping(path, load):
    try:
        data = load(path)
    except (ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a YAML mapping")
    return data


def inside(root, path):
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError(f"Expected a file within {root}: {path}")
    return resolved


def files(root, base, selectors, extensions):
    if not isinstance(selectors, list) or not selectors:
        raise ValueError("File selectors must be a non-empty list")
    seen = set()
    for selector in selectors:
        if not isinstance(selector,str) or not selector.strip() or Path(selector).is_absolute():
            raise ValueError(f"Expected relative file, directory or glob: {selector!r}")
        candidates = []
        for match in sorted(base.glob(selector)):
            if match.is_dir() and match == base / selector:
                candidates.extend(sorted(p for p in match.rglob("*") if p.is_file()))
            elif match.is_file():
                candidates.append(match)
        matches = [p for p in candidates if p.suffix.lower() in extensions]
        if not matches:
            raise ValueError(f"No matching {extensions} files: {base} / {selector}")
        for path in matches:
            resolved = inside(root, path)
            if resolved not in seen:
                seen.add(resolved)
                yield resolved


def text_file(root, base, name):
    if not isinstance(name,str) or Path(name).is_absolute() or Path(name).suffix.lower()!=".txt":
        raise ValueError(f"Expected relative .txt file: {name!r}")
    path = inside(root, base/name)
    if path.suffix.lower()!=".txt":
        raise ValueError(f"Invalid text file: {path}")
    text = path.read_text(encoding="utf-8").removesuffix("\n")
    if not text.strip():
        raise ValueError(f"Empty text file: {path}")
    return text


def expand(root, base, obj, fields):
    if not isinstance(obj,dict):
        raise ValueError(f"{base}: expected a mapping")
    for field in fields:
        key = field+"_file"
        if key in obj:
            if field in obj:
                raise ValueError(f"Use either {key} or {field}")
            obj[field] = text_file(root,base,obj.pop(key))


def resolve(filename, load):
    path = Path(filename).resolve(strict=True)
    base = path.parent
    root = base.parent if base.name=="experiments" else base
    manifest = read_mapping(path, load)
    for section, selector in (("scenarios","scenario_files"),("configs","config_files")):
        entries = manifest.setdefault(section,{})
        if not isinstance(entries,dict):
            raise ValueError(f"{section} must be a mapping")
        origins = {k:path for k in entries}
        if selector in manifest:
            for src in files(root,base,manifest.pop(selector),(".yaml",".yml")):
                obj = read_mapping(src,load)
                label = obj.pop("id",src.stem)
                if not isinstance(label,str) or not label.strip():
                    raise ValueError(f"{src}: invalid id")
                if label in entries:
                    raise ValueError(f"Duplicate {section} ID {label}: {origins[label]} and {src}")
                entries[label],origins[label] = obj,src
        if not entries:
            raise ValueError(f"No {section} selected")
        for label,obj in entries.items():
            src = origins[label]
            if not isinstance(obj,dict) or not obj:
                raise ValueError(f"{src}: invalid {section} entry {label}")
            if section=="scenarios":
                expand(root,src.parent,obj.get("input"),("character","persona","lore","memory","state","user"))
            else:
                expand(root,src.parent,obj,("system",))
    if "prompt_files" in manifest:
        variants = {}
        for src in files(root,base,manifest.pop("prompt_files"),(".txt",)):
            prompt = text_file(root,src.parent,src.name)
            for label,cfg in manifest["configs"].items():
                if "system" in cfg:
                    raise ValueError("prompt_files requires configurations without system/system_file")
                variant = f"{label}__{src.stem}"
                if variant in variants:
                    raise ValueError(f"Duplicate variant {variant}")
                variants[variant] = dict(cfg,system=prompt)
        manifest["configs"] = variants
    return manifest
