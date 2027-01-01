"""
Languages of the game. Its texts are in English, and locale/<language>.json has the translations.

The original client can already load them, in the format of gettext (.mo). The names in the configuration are not
looked up there, so the server sends them translated.
"""
import functools
import json
import os
import struct

from bundle import LOCALE_DIR

DEFAULT = "en"
LANGUAGES = {"es": "Español", "en": "English"}

# What can be read in the configuration. Everything else is for the game: kinds, files...
CONFIG_TEXTS = (
    "categories/*/name", "categories/*/sub/*/name", "collections/*/name", "inventory_items/*/name",
    "inventory_items/*/description", "items/*/name", "levels/*/name", "magics/*/name", "magics/*/description",
    "offer_packs/*/name", "social_items/*/workers", "units_collections_categories/*/category_name",
    "units_collections_categories/*/category_name_es", "neighbor_assists/*/task", "neighbor_assists/*/action",
    "neighbor_assists/*/notification", "findable_items/*/title", "findable_items/*/description",
)

def known(language) -> str:
    return language if language in LANGUAGES else DEFAULT

@functools.cache
def catalog(language: str) -> dict:
    if known(language) == DEFAULT:
        return {}
    with open(os.path.join(LOCALE_DIR, language + ".json"), encoding="utf-8") as f:
        return json.load(f)

@functools.cache
def catalog_mo(language: str) -> bytes:
    "As msgfmt does: a header, where each text is, and the texts"
    texts = {"": "Content-Type: text/plain; charset=UTF-8\n", **catalog(language)}
    pairs = sorted((text.encode(), translation.encode()) for text, translation in texts.items())
    tables, data, start = [], b"", 28 + 16 * len(pairs)
    for side in range(2):
        for pair in pairs:
            tables.append(struct.pack("<II", len(pair[side]), start + len(data)))
            data += pair[side] + b"\0"
    header = struct.pack("<7I", 0x950412de, 0, len(pairs), 28, 28 + 8 * len(pairs), 0, 0)
    return header + b"".join(tables) + data

def translate_config(config: dict, language: str) -> dict:
    "Returns a copy, and only of what changes. The server goes on in English"
    texts = catalog(language)

    def translate(value, path):
        if not path:
            return texts.get(value, value) if isinstance(value, str) else value
        key, rest = path[0], path[1:]
        if isinstance(value, list):
            return [translate(child, rest) for child in value]
        if key == "*":
            return {name: translate(child, rest) for name, child in value.items()}
        return {**value, key: translate(value[key], rest)} if key in value else value

    for path in CONFIG_TEXTS if texts else ():
        config = translate(config, path.split("/"))
    return config
