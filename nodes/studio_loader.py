"""Load one still from a Studio card, keeping the saved picture ID stable."""

from ..connection import make_client, read_credentials
from .character_loader import _extract_id
from .picture_loader import PixlStashPictureLoader


class _StudioLoader(PixlStashPictureLoader):
    FUNCTION = "load_studio"
    collection: str
    item_label: str

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "studio_item": (
                    ["(loading…)"],
                    {"tooltip": f"Choose {cls.item_label} from Studio."},
                ),
                "angle": (
                    ["(loading…)"],
                    {"tooltip": "Choose a still from the selected Studio card."},
                ),
            },
            "optional": {
                "pixlstash_project": (
                    "PIXLSTASH_PROJECT",
                    {
                        "forceInput": True,
                        "tooltip": "Wire a Project Loader to filter the list.",
                    },
                ),
            },
        }

    @classmethod
    def IS_CHANGED(cls, studio_item, angle, pixlstash_project=""):
        # The card's wearer and stills change on the server while the inputs
        # stay the same, so the cache key is what the card resolves to now.
        # On any failure load_studio runs and reports the error itself.
        try:
            _, picture_id, set_id, character_id = cls._resolve(
                studio_item, angle, pixlstash_project
            )
        except Exception:  # noqa: BLE001
            return float("nan")
        return repr((picture_id, set_id, character_id))

    @classmethod
    def VALIDATE_INPUTS(cls, studio_item, angle):
        # ComfyUI only knows the placeholder. Validate live membership at run time.
        return True

    @classmethod
    def _resolve(cls, studio_item, angle, pixlstash_project):
        """Return the client, picture id, set id and character id to load."""
        item_id = _extract_id(studio_item)
        picture_id = _extract_id(angle)
        if not item_id or not picture_id:
            raise RuntimeError(f"PixlStash: choose {cls.item_label} and an angle.")

        url, token, verify_ssl = read_credentials()
        if not url or not token:
            raise RuntimeError(
                "Configure the URL and API token in ComfyUI Settings › PixlStash."
            )
        client = make_client(url, token, verify_ssl, min_server_version="2.1.0")
        params = {"stills_only": "true"}
        if pixlstash_project:
            params["project_id"] = pixlstash_project
        overview = client.get("/api/v1/studio/overview", params=params).json()
        item = next(
            (row for row in overview[cls.collection] if str(row["id"]) == item_id),
            None,
        )
        if item is None:
            raise RuntimeError(
                f"PixlStash: choose {cls.item_label} in the current project."
            )
        cast = cls.collection == "cast"
        pictures = (
            item["headshot_ids"] + item["body_ids"] if cast else item["picture_ids"]
        )
        if int(picture_id) not in pictures:
            raise RuntimeError(
                "PixlStash: this angle is unavailable. Select an angle again."
            )
        return (
            client,
            int(picture_id),
            "" if cast else item_id,
            item_id if cast else str(item.get("character_id") or ""),
        )

    def load_studio(self, studio_item, angle, pixlstash_project=""):
        client, picture_id, set_id, character_id = self._resolve(
            studio_item, angle, pixlstash_project
        )
        return self._load_images(
            client, [picture_id], pixlstash_project, set_id, character_id
        )


class PixlStashLocationLoader(_StudioLoader):
    collection = "locations"
    item_label = "a location"


class PixlStashWardrobeLoader(_StudioLoader):
    collection = "outfits"
    item_label = "an outfit"


class PixlStashPropLoader(_StudioLoader):
    collection = "props"
    item_label = "a prop"


class PixlStashCastLoader(_StudioLoader):
    collection = "cast"
    item_label = "a cast member"
