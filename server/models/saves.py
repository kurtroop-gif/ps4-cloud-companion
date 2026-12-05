import re


class GameLimitReached(Exception):
    pass


LEGACY_SAVE_TIMESTAMP = re.compile(r"\s+-\s+\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}:\d{2}$")


def save_info(row):
    save = {key: row[key] for key in ("id", "title_id", "game_name", "size", "created_at",
                                     "game_title", "save_subtitle", "dir_name")}
    if row["ps4_user_id"] is not None:
        save.update(ps4_user_id=row["ps4_user_id"], ps4_user_name=row["ps4_user_name"])
    catalog_title = row["catalog_title"] if "catalog_title" in row.keys() else None
    title_id = save["title_id"]
    legacy_name = save["game_name"]
    game_title, subtitle = save["game_title"], save["save_subtitle"]

    if catalog_title and not subtitle and game_title and legacy_name == title_id:
        # Some games store a per-save label in MAINTITLE. The native client
        # supplies the Title ID as game_name if the application title is unavailable.
        if game_title.casefold() != catalog_title.casefold():
            subtitle = LEGACY_SAVE_TIMESTAMP.sub("", game_title)
        game_title = catalog_title
    if catalog_title and not game_title and not subtitle and not save["dir_name"]:
        if legacy_name.casefold() not in {catalog_title.casefold(), title_id.casefold()}:
            subtitle = LEGACY_SAVE_TIMESTAMP.sub("", legacy_name)
    save["game_title"] = game_title or catalog_title or legacy_name or title_id
    save["save_subtitle"] = subtitle
    return save
