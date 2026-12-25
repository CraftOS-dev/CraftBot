"""Google Slides client: whole decks, slides, texts, pictures, tables, charts.

The Slides API does the work inside a presentation; the Drive API finds,
copies, exports, imports and shares the files (``_google_files.py``).

A presentation may be given as a link, an id or its exact name. A slide is
its number, from 1. An element is its id, or ``title``, ``subtitle`` or
``body`` together with the slide. Places are percent of the slide.
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from .._google_api import GoogleApi, clean, compact, fail, ok
from .._google_common import GoogleApiClientMixin, GoogleCredential
from .._google_files import FILES, UPLOAD, GoogleFiles, read_local, write_new
from . import _parts as part
from ._parts import listed, new_id

logger = get_logger(__name__)

API = "https://slides.googleapis.com/v1/presentations"
_EXPORTS = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".pdf": "application/pdf",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".txt": "text/plain",
}
_IMPORTS = {
    ".pptx": _EXPORTS[".pptx"],
    ".ppt": "application/vnd.ms-powerpoint",
    ".odp": _EXPORTS[".odp"],
}
_PICTURES = {"image/png", "image/jpeg", "image/gif"}
_SHAPES = {
    "rectangle": "RECTANGLE",
    "rounded_rectangle": "ROUND_RECTANGLE",
    "circle": "ELLIPSE",
    "triangle": "TRIANGLE",
    "diamond": "DIAMOND",
    "hexagon": "HEXAGON",
    "star": "STAR_5",
    "arrow": "RIGHT_ARROW",
    "left_arrow": "LEFT_ARROW",
    "up_arrow": "UP_ARROW",
    "down_arrow": "DOWN_ARROW",
    "chevron": "CHEVRON",
    "callout": "WEDGE_ROUND_RECTANGLE_CALLOUT",
    "cloud": "CLOUD",
    "heart": "HEART",
}
_DASHES = {"solid": "SOLID", "dashed": "DASH", "dotted": "DOT"}
_ORDER = {
    "front": "BRING_TO_FRONT",
    "forward": "BRING_FORWARD",
    "backward": "SEND_BACKWARD",
    "back": "SEND_TO_BACK",
}
_SIZES = {"small": "SMALL", "medium": "MEDIUM", "large": "LARGE"}
_VERTICAL = {"top": "TOP", "middle": "MIDDLE", "bottom": "BOTTOM"}
# Enough of every slide to read it and to change it.
_SLIDES = "presentationId,title,pageSize,slides(objectId,slideProperties,pageElements)"

GOOGLE_SLIDES = IntegrationSpec(
    name="google_slides",
    platform_id="google_slides",
    cred_class=GoogleCredential,
    cred_file="google_slides.json",
)


def pick_word(value: Any, words: Dict[str, str], what: str) -> str:
    text = str(value or "").strip().lower().replace(" ", "_")
    if text not in words:
        raise ValueError(f"{what} is one of: {', '.join(words)}.")
    return words[text]


@register_client
class GoogleSlidesClient(
    GoogleFiles, GoogleApi, GoogleApiClientMixin, BasePlatformClient
):
    spec = GOOGLE_SLIDES
    PLATFORM_ID = GOOGLE_SLIDES.platform_id
    API_NAME = "Google Slides API"
    DISPLAY_NAME = "Google Slides"
    FILE_TYPE = "application/vnd.google-apps.presentation"
    FILE_WORD = "presentation"

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[GoogleCredential] = None

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Google Slides has no messages.")

    # ── plumbing ─────────────────────────────────────────────────────

    def _get(self, deck: str, fields: str, **params: Any) -> Dict[str, Any]:
        """Parts of a presentation; an error becomes the action's message."""
        found = self._google(
            "GET", f"{API}/{deck}", params={"fields": fields, **params}
        )
        if "error" in found:
            raise ValueError(found["error"])
        return found["result"]

    def _change(
        self, deck: str, requests: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Apply changes together: all of them or none."""
        if not requests:
            return []
        done = self._google(
            "POST", f"{API}/{deck}:batchUpdate", json={"requests": requests}
        )
        if "error" in done:
            raise ValueError(done["error"])
        return done["result"].get("replies") or [{} for _ in requests]

    @staticmethod
    def _slide(deck: Dict[str, Any], value: Any) -> Dict[str, Any]:
        """A slide by its number, or by its id."""
        slides = deck.get("slides") or []
        text = str(value if value is not None else "").strip()
        for slide in slides:
            if slide.get("objectId") == text:
                return slide
        if text.lstrip("-").isdigit():
            number = int(text)
            if number == -1:
                number = len(slides)
            if 1 <= number <= len(slides):
                return slides[number - 1]
        raise ValueError(
            f"There is no slide '{value}'. The presentation has {len(slides)} slides."
        )

    def _slides(self, deck: Dict[str, Any], values: Any) -> List[Dict[str, Any]]:
        """Several slides in the order of the presentation; none means all."""
        slides = deck.get("slides") or []
        if not listed(values):
            return slides
        wanted = {self._slide(deck, v)["objectId"] for v in listed(values)}
        return [s for s in slides if s["objectId"] in wanted]

    def _element(
        self, deck: Dict[str, Any], element: str, slide: Any = None
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """An element with its slide, by id or by what it is on a slide."""
        text = str(element or "").strip()
        for page in deck.get("slides") or []:
            for item in part.walk(page.get("pageElements")):
                if item.get("objectId") == text:
                    return item, page
        if slide is not None:
            page = self._slide(deck, slide)
            items = list(part.walk(page.get("pageElements")))
            same = [i for i in items if part.kind_of(i) == text.lower()]
            if len(same) == 1:
                return same[0], page
            known = ", ".join(f"{part.kind_of(i)} {i.get('objectId')}" for i in items)
            raise ValueError(
                f"Slide {slide} has {'several' if same else 'no'} '{element}'. It has: "
                f"{known or 'nothing'}."
            )
        raise ValueError(
            f"There is no element '{element}'. Take an id from get_google_slide, or "
            "name the slide too."
        )

    def _public_picture(self, source: str) -> Tuple[str, Optional[str]]:
        """An address Google can fetch. A local file goes up to Drive for the
        moment of inserting; the second value is that file, to be deleted."""
        text = str(source or "").strip()
        if text.startswith(("http://", "https://")):
            return text, None
        path = Path(text).expanduser()
        kind = mimetypes.guess_type(path.name)[0]
        if kind not in _PICTURES:
            raise ValueError("A picture is a web address, or a PNG, JPG or GIF file.")
        data = read_local(text)
        if len(data) > 50 * 1024 * 1024:
            raise ValueError(f"{path} is larger than 50 MB.")
        made = self._google(
            "POST",
            UPLOAD,
            params={"uploadType": "media", "fields": "id"},
            content=data,
            headers={"Content-Type": kind},
            timeout=300.0,
        )
        if "error" in made:
            raise ValueError(made["error"])
        ident = made["result"]["id"]
        shared = self._google(
            "POST",
            f"{FILES}/{ident}/permissions",
            json={"type": "anyone", "role": "reader"},
        )
        if "error" in shared:
            self._drop(ident)
            raise ValueError(
                f"Google needs a link to fetch the picture, and refused one: "
                f"{shared['error']} Use a picture with a web address instead."
            )
        return f"https://drive.google.com/uc?export=download&id={ident}", ident

    def _drop(self, ident: Optional[str]) -> None:
        if ident:
            self._google("DELETE", f"{FILES}/{ident}")

    def _with_pictures(
        self, sources: List[str], use: Callable[[Dict[str, str]], Any]
    ) -> Any:
        """Run ``use`` with an address per picture, then clean up."""
        links: Dict[str, str] = {}
        borrowed: List[Optional[str]] = []
        try:
            for source in dict.fromkeys(sources):
                links[source], ident = self._public_picture(source)
                borrowed.append(ident)
            return use(links)
        finally:
            for ident in borrowed:
                self._drop(ident)

    # ── files ────────────────────────────────────────────────────────

    def list_presentations(
        self,
        search: Optional[str] = None,
        containing: Optional[str] = None,
        mine: bool = False,
        folder: Optional[str] = None,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        return self._files(search, containing, mine, folder, limit, page)

    def get_presentation(self, presentation: str) -> Result:
        """Every slide with its texts and notes."""
        ident = self._file_id(presentation)
        deck = self._get(ident, f"{_SLIDES},layouts(objectId,layoutProperties)")
        names = {
            x["objectId"]: (x.get("layoutProperties") or {}).get("displayName")
            for x in deck.get("layouts") or []
        }
        out = []
        for number, slide in enumerate(deck.get("slides") or [], 1):
            about = slide.get("slideProperties") or {}
            texts, others = [], []
            for item in part.walk(slide.get("pageElements")):
                kind = part.kind_of(item)
                text = part.read_text((item.get("shape") or {}).get("text"))
                if kind == "table":
                    texts += [" | ".join(r) for r in part.table_rows(item["table"])]
                elif text and kind != "title":
                    texts.append(text)
                elif not item.get("shape"):
                    others.append(kind)
            out.append(
                compact(
                    {
                        "slide": number,
                        "title": part.title_of(slide) or None,
                        "layout": names.get(about.get("layoutObjectId")),
                        "text": "\n".join(texts) or None,
                        "holds": others,
                        "notes": part.notes_of(slide)[1] or None,
                        "hidden": about.get("isSkipped") or None,
                    }
                )
            )
        return ok(
            {
                "id": ident,
                "title": deck.get("title"),
                "link": f"https://docs.google.com/presentation/d/{ident}/edit",
                "slides": out,
            }
        )

    def create_presentation(
        self,
        title: str,
        slides: Optional[List[Dict[str, Any]]] = None,
        template: Optional[str] = None,
        folder: Optional[str] = None,
        colors: Optional[Dict[str, str]] = None,
        font: Optional[str] = None,
    ) -> Result:
        """A new deck, with all its slides. ``template`` lends its look: the
        copy keeps the theme and loses the old slides."""
        if template:
            made = self._copy_file(self._file_id(template), title, folder)
            if "error" in made:
                return made
            ident = made["result"]["id"]
        else:
            made = self._google(
                "POST", API, params={"fields": "presentationId"}, json={"title": title}
            )
            if "error" in made:
                return made
            ident = made["result"]["presentationId"]
        out: Dict[str, Any] = {
            "id": ident,
            "title": title,
            "link": f"https://docs.google.com/presentation/d/{ident}/edit",
        }
        # The file exists now, so a later problem is a note and not a failure.
        try:
            if listed(slides):
                old = [
                    s["objectId"]
                    for s in self._get(ident, "slides.objectId").get("slides") or []
                ]
                out["slides"] = len(self._add(ident, listed(slides), None))
                self._change(ident, [{"deleteObject": {"objectId": i}} for i in old])
            if colors or font:
                self.set_look(ident, colors, font)
        except ValueError as e:
            out["note"] = f"Created, but not finished: {e}"
        if folder and not template:
            moved = self._put_in_folder(ident, folder)
            if "error" in moved:
                out["note"] = (
                    f"Created in My Drive, not in the folder: {moved['error']}"
                )
        return ok(out)

    def rename_presentation(self, presentation: str, name: str) -> Result:
        return self._rename_file(self._file_id(presentation), name)

    def copy_presentation(
        self,
        presentation: str,
        name: Optional[str] = None,
        folder: Optional[str] = None,
    ) -> Result:
        return self._copy_file(self._file_id(presentation), name, folder)

    def trash_presentation(self, presentation: str) -> Result:
        return self._trash_file(self._file_id(presentation))

    def share_presentation(
        self,
        presentation: str,
        who: Optional[str] = None,
        role: str = "viewer",
        notify: bool = True,
        message: Optional[str] = None,
    ) -> Result:
        return self._share_file(self._file_id(presentation), who, role, notify, message)

    def export_presentation(self, presentation: str, file: str) -> Result:
        kind = Path(file).suffix.lower()
        if kind not in _EXPORTS:
            raise ValueError(f"The file ends in {', '.join(_EXPORTS)}.")
        if Path(file).expanduser().exists():
            raise ValueError(f"{file} exists already. Choose another name.")
        found = self._export_bytes(self._file_id(presentation), _EXPORTS[kind])
        if "error" in found:
            return found
        return ok(
            {"file": write_new(file, found["result"]), "bytes": len(found["result"])}
        )

    def import_file(
        self, file: str, name: Optional[str] = None, folder: Optional[str] = None
    ) -> Result:
        source = Path(file).expanduser()
        kind = _IMPORTS.get(source.suffix.lower())
        if not kind:
            raise ValueError(f"The file must be one of: {', '.join(_IMPORTS)}.")
        return self._import_bytes(read_local(file), kind, name or source.stem, folder)

    # ── slides ───────────────────────────────────────────────────────

    def list_layouts(self, presentation: str) -> Result:
        deck = self._get(
            self._file_id(presentation),
            "layouts(objectId,layoutProperties,pageElements(shape.placeholder))",
        )
        out = []
        for layout in deck.get("layouts") or []:
            about = layout.get("layoutProperties") or {}
            places = part.places_of(layout)
            out.append(
                {
                    "layout": about.get("displayName") or about.get("name"),
                    "holds": {k: len(v) for k, v in places.items() if v},
                }
            )
        return ok({"layouts": out})

    @staticmethod
    def _find_layout(deck: Dict[str, Any], wanted: Any) -> Dict[str, Any]:
        """A layout by the short word, or by its name in this theme."""
        layouts = deck.get("layouts") or []
        text = str(wanted).strip()
        word = part.LAYOUTS.get(text.lower().replace(" ", "_"))
        for layout in layouts:
            about = layout.get("layoutProperties") or {}
            if word and about.get("name") == word:
                return layout
            if text.lower() in (
                str(about.get("displayName")).lower(),
                str(about.get("name")).lower(),
            ):
                return layout
        names = ", ".join(
            str((x.get("layoutProperties") or {}).get("displayName")) for x in layouts
        )
        raise ValueError(f"This theme has no layout '{wanted}'. It has: {names}.")

    def _choose_layout(
        self, deck: Dict[str, Any], content: Dict[str, Any]
    ) -> Dict[str, Any]:
        """The layout asked for, the usual one for this content, or in a theme
        of its own the tightest one that has room for it."""
        if content.get("layout"):
            return self._find_layout(deck, content["layout"])
        try:
            return self._find_layout(deck, part.guess_layout(content))
        except ValueError:
            pass
        needs = {
            "title": int(bool(content.get("title"))),
            "body": 2
            if content.get("right")
            else int(any(content.get(k) for k in ("body", "left", "subtitle"))),
        }
        fitting = []
        for layout in deck.get("layouts") or []:
            places = {k: len(v) for k, v in part.places_of(layout).items()}
            room = places["body"] + (places["subtitle"] if needs["body"] < 2 else 0)
            if places["title"] >= needs["title"] and room >= needs["body"]:
                fitting.append((sum(places.values()), layout))
        if not fitting:
            raise ValueError("This theme has no layout with room for this content.")
        return min(fitting, key=lambda f: f[0])[1]

    def _slide_requests(
        self,
        deck: Dict[str, Any],
        content: Dict[str, Any],
        index: Optional[int],
        links: Dict[str, str],
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """One new slide: its layout, its texts, and what is added to it."""
        unknown = [k for k in content if k not in part.CONTENT]
        if unknown:
            raise ValueError(
                f"Unknown part {', '.join(unknown)}. A slide has: "
                f"{', '.join(part.CONTENT)}."
            )
        page = part.page_size(deck)
        extras = [k for k in ("image", "table", "chart") if content.get(k)]
        if len(extras) > 1:
            raise ValueError("A slide takes one image, table or chart here.")
        layout = self._choose_layout(deck, content)
        wanted = (layout.get("layoutProperties") or {}).get("displayName")
        places = part.places_of(layout)
        texts: List[Tuple[Dict[str, Any], Any]] = []
        for name, spots in (
            ("title", places["title"]),
            ("subtitle", places["subtitle"]),
        ):
            if content.get(name):
                # Some layouts call the second line a body.
                spot = (spots or (places["body"] if name == "subtitle" else []))[:1]
                if not spot:
                    raise ValueError(f"The layout '{wanted}' has no {name}.")
                texts.append((spot[0], content[name]))
        bodies = list(places["body"])
        if content.get("left") or content.get("right"):
            if len(bodies) < 2:
                raise ValueError(f"The layout '{wanted}' has no two columns.")
            columns = [content.get("left") or content.get("body"), content.get("right")]
            texts += [(b, c) for b, c in zip(bodies, columns) if c]
        elif content.get("body"):
            spot = bodies or places["subtitle"]
            if not spot:
                raise ValueError(f"The layout '{wanted}' has no body.")
            texts.append((spot[0], content["body"]))
        ident = new_id("s")
        create: Dict[str, Any] = {
            "objectId": ident,
            "slideLayoutReference": {"layoutId": layout["objectId"]},
        }
        if index is not None:
            create["insertionIndex"] = index
        # Every place gets a known id, so empty ones can be taken away again.
        spots = [*places["title"], *places["subtitle"], *bodies]
        ids = {id(s): new_id("p") for s in spots}
        if spots:
            create["placeholderIdMappings"] = [
                {
                    "layoutPlaceholder": {"type": s["type"], "index": s["index"]},
                    "objectId": ids[id(s)],
                }
                for s in spots
            ]
        requests: List[Dict[str, Any]] = [{"createSlide": create}]
        for spot, value in texts:
            requests += part.text_requests(
                ids[id(spot)], value, numbered=bool(content.get("numbered"))
            )
        used = {id(s) for s, _v in texts}
        free = [s for s in spots if id(s) not in used]
        area = dict(part.UNDER_TITLE if content.get("title") else _WHOLE)
        if extras and content.get("body"):
            columns = [f for f in free if f in bodies]
            if columns:  # the empty second column
                area = part.box_of(columns[-1]["element"], page)
            else:  # one wide body: it moves over to the left half
                spot = next(p for p, v in texts if v is content["body"])
                box = part.box_of(spot["element"], page)
                half = {**box, "left": 4, "width": 44}
                area = {**box, "left": 52, "width": 44}
                requests.append(
                    {
                        "updatePageElementTransform": {
                            "objectId": ids[id(spot)],
                            "applyMode": "ABSOLUTE",
                            "transform": part.moved(spot["element"], half, page),
                        }
                    }
                )
        requests += [{"deleteObject": {"objectId": ids[id(s)]}} for s in free]
        if content.get("image"):
            requests.append(
                {
                    "createImage": {
                        "objectId": new_id(),
                        "url": links[content["image"]],
                        "elementProperties": part.placed(ident, area, page),
                    }
                }
            )
        if content.get("table"):
            requests += self._table_requests(ident, content["table"], area, page)[1]
        if content.get("chart"):
            requests.append(self._chart_request(ident, content["chart"], area, page))
        if content.get("background"):
            requests.append(self._background(ident, content["background"], links))
        return ident, requests

    def _add(
        self, ident: str, slides: List[Dict[str, Any]], at: Optional[int]
    ) -> List[str]:
        """Create slides in one step, then write their notes."""
        deck = self._get(
            ident, "pageSize,layouts(objectId,layoutProperties,pageElements)"
        )
        contents = [
            {"title": s} if isinstance(s, str) else dict(s) for s in listed(slides)
        ]
        pictures = [c["image"] for c in contents if c.get("image")]
        pictures += [
            c["background"] for c in contents if _is_picture(c.get("background"))
        ]

        def build(links: Dict[str, str]) -> List[str]:
            made, requests = [], []
            for number, content in enumerate(contents):
                index = None if at is None else at + number
                try:
                    slide, wanted = self._slide_requests(deck, content, index, links)
                except ValueError as e:
                    raise ValueError(f"Slide {number + 1} of the list: {e}") from None
                made.append(slide)
                requests += wanted
            self._change(ident, requests)
            return made

        made = self._with_pictures(pictures, build)
        notes = {
            slide: c["notes"] for slide, c in zip(made, contents) if c.get("notes")
        }
        if notes:
            now = self._get(ident, "slides(objectId,slideProperties)")
            requests = []
            for slide in now.get("slides") or []:
                if slide["objectId"] in notes:
                    requests += self._notes_requests(slide, notes[slide["objectId"]])
            self._change(ident, requests)
        return made

    def add_slides(
        self,
        presentation: str,
        slides: List[Dict[str, Any]],
        position: Optional[int] = None,
    ) -> Result:
        if not listed(slides):
            raise ValueError("Give at least one slide.")
        ident = self._file_id(presentation)
        at = None if position is None else max(int(position) - 1, 0)
        made = self._add(ident, listed(slides), at)
        now = self._get(ident, "slides.objectId").get("slides") or []
        order = [s["objectId"] for s in now]
        return ok({"added": [order.index(i) + 1 for i in made if i in order]})

    def get_slide(self, presentation: str, slide: int) -> Result:
        """Everything on a slide, with ids and places."""
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES)
        page = self._slide(deck, slide)
        size = part.page_size(deck)
        return ok(
            compact(
                {
                    "slide": deck["slides"].index(page) + 1,
                    "id": page["objectId"],
                    "size_points": [round(x / part.EMU) for x in size],
                    "elements": [
                        part.described(e, size) for e in page.get("pageElements") or []
                    ],
                    "notes": part.notes_of(page)[1] or None,
                }
            )
        )

    def save_slide_images(
        self,
        presentation: str,
        folder: str,
        slides: Optional[List[int]] = None,
        size: str = "large",
    ) -> Result:
        """Slides as PNG files, to look at them or to use them elsewhere."""
        width = pick_word(size, _SIZES, "size")
        ident = self._file_id(presentation)
        deck = self._get(ident, "slides.objectId")
        order = [s["objectId"] for s in deck.get("slides") or []]
        target = Path(folder).expanduser()
        out = []
        for page in self._slides(deck, slides)[:100]:
            found = self._google(
                "GET",
                f"{API}/{ident}/pages/{page['objectId']}/thumbnail",
                params={
                    "thumbnailProperties.mimeType": "PNG",
                    "thumbnailProperties.thumbnailSize": width,
                },
            )
            if "error" in found:
                return found
            try:
                picture = httpx.get(
                    found["result"]["contentUrl"], follow_redirects=True, timeout=60.0
                )
                picture.raise_for_status()
            except httpx.HTTPError as e:
                return fail(f"Could not load the picture of a slide: {e}")
            number = order.index(page["objectId"]) + 1
            name = target / f"slide-{number:02d}.png"
            count = 2
            while name.exists():
                name = target / f"slide-{number:02d}-{count}.png"
                count += 1
            out.append({"slide": number, "file": write_new(str(name), picture.content)})
        return ok({"images": out})

    def duplicate_slide(self, presentation: str, slide: int) -> Result:
        """The copy comes right after the slide."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "slides.objectId")
        page = self._slide(deck, slide)
        self._change(ident, [{"duplicateObject": {"objectId": page["objectId"]}}])
        return ok({"copy": deck["slides"].index(page) + 2})

    def move_slides(self, presentation: str, slides: List[int], to: int) -> Result:
        """Put slides so that the first of them becomes number ``to``."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "slides.objectId")
        if not listed(slides):
            raise ValueError("Say which slides to move.")
        moving = [s["objectId"] for s in self._slides(deck, slides)]
        order = [s["objectId"] for s in deck["slides"]]
        staying = [i for i in order if i not in moving]
        place = min(max(int(to) - 1, 0), len(staying))
        # Google wants the place in the order from before the move.
        index = order.index(staying[place]) if place < len(staying) else len(order)
        self._change(
            ident,
            [
                {
                    "updateSlidesPosition": {
                        "slideObjectIds": moving,
                        "insertionIndex": index,
                    }
                }
            ],
        )
        return ok({"moved": len(moving), "to": place + 1})

    def delete_slides(self, presentation: str, slides: List[int]) -> Result:
        ident = self._file_id(presentation)
        deck = self._get(ident, "slides.objectId")
        if not listed(slides):
            raise ValueError("Say which slides to delete.")
        gone = [s["objectId"] for s in self._slides(deck, slides)]
        self._change(ident, [{"deleteObject": {"objectId": i}} for i in gone])
        return ok({"deleted": len(gone), "left": len(deck["slides"]) - len(gone)})

    def hide_slides(
        self, presentation: str, slides: List[int], hidden: bool = True
    ) -> Result:
        """Hidden slides are skipped when the user presents."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "slides.objectId")
        if not listed(slides):
            raise ValueError("Say which slides.")
        found = self._slides(deck, slides)
        self._change(
            ident,
            [
                {
                    "updateSlideProperties": {
                        "objectId": s["objectId"],
                        "slideProperties": {"isSkipped": bool(hidden)},
                        "fields": "isSkipped",
                    }
                }
                for s in found
            ],
        )
        return ok({"slides": len(found), "hidden": bool(hidden)})

    @staticmethod
    def _notes_requests(slide: Dict[str, Any], notes: str) -> List[Dict[str, Any]]:
        ident, old = part.notes_of(slide)
        if not ident:
            raise ValueError("This slide has no place for speaker notes.")
        out: List[Dict[str, Any]] = []
        if old:
            out.append(
                {"deleteText": {"objectId": ident, "textRange": {"type": "ALL"}}}
            )
        if notes:
            out.append(
                {
                    "insertText": {
                        "objectId": ident,
                        "text": str(notes),
                        "insertionIndex": 0,
                    }
                }
            )
        return out

    def set_notes(self, presentation: str, notes: Dict[str, str]) -> Result:
        """Speaker notes by slide number."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "slides(objectId,slideProperties)")
        requests = []
        for number, text in (notes or {}).items():
            requests += self._notes_requests(self._slide(deck, number), text)
        if not notes:
            raise ValueError("Give the notes by slide number.")
        self._change(ident, requests)
        return ok({"slides": len(notes)})

    @staticmethod
    def _background(page: str, value: str, links: Dict[str, str]) -> Dict[str, Any]:
        fill = (
            {"stretchedPictureFill": {"contentUrl": links[value]}}
            if _is_picture(value)
            else part.solid(value)
        )
        kind = next(iter(fill))
        fields = f"pageBackgroundFill.{kind}" + (
            ".contentUrl" if kind == "stretchedPictureFill" else ".color"
        )
        return {
            "updatePageProperties": {
                "objectId": page,
                "pageProperties": {"pageBackgroundFill": fill},
                "fields": fields,
            }
        }

    def set_background(
        self, presentation: str, background: str, slides: Optional[List[int]] = None
    ) -> Result:
        """A color, or a picture that fills the slide."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "slides.objectId")
        found = self._slides(deck, slides)
        if not found:
            raise ValueError("The presentation has no slides.")
        pictures = [background] if _is_picture(background) else []
        self._with_pictures(
            pictures,
            lambda links: self._change(
                ident,
                [self._background(s["objectId"], background, links) for s in found],
            ),
        )
        return ok({"slides": len(found)})

    def set_look(
        self,
        presentation: str,
        colors: Optional[Dict[str, str]] = None,
        font: Optional[str] = None,
    ) -> Result:
        """Theme colors for the whole deck, and one font for all its texts."""
        if not colors and not font:
            raise ValueError("Give colors or a font.")
        ident = self._file_id(presentation)
        requests: List[Dict[str, Any]] = []
        if colors:
            wanted = {}
            for name, value in colors.items():
                key = _THEME_WORDS.get(str(name).strip().lower(), str(name).upper())
                if key not in part.THEME:
                    raise ValueError(
                        f"Unknown theme color '{name}'. Use: {', '.join(_THEME_WORDS)}, "
                        "accent2 to accent6."
                    )
                wanted[key] = part.rgb(value)
            masters = self._get(
                ident, "masters(objectId,pageProperties.colorScheme)"
            ).get("masters")
            for master in masters or []:
                scheme = (master.get("pageProperties") or {}).get("colorScheme") or {}
                old = {
                    c["type"]: c.get("color") or {} for c in scheme.get("colors") or []
                }
                missing = [k for k in part.THEME if k not in old and k not in wanted]
                if missing:
                    raise ValueError(
                        f"Google did not say all colors of this theme: {missing}."
                    )
                requests.append(
                    {
                        "updatePageProperties": {
                            "objectId": master["objectId"],
                            "pageProperties": {
                                "colorScheme": {
                                    "colors": [
                                        {"type": k, "color": wanted.get(k, old.get(k))}
                                        for k in part.THEME
                                    ]
                                }
                            },
                            "fields": "colorScheme.colors",
                        }
                    }
                )
        if font:
            deck = self._get(ident, _SLIDES)
            for slide in deck.get("slides") or []:
                for item in part.walk(slide.get("pageElements")):
                    for cell in _written(item):
                        requests.append(
                            {
                                "updateTextStyle": {
                                    "objectId": item["objectId"],
                                    **cell,
                                    "textRange": {"type": "ALL"},
                                    "style": {"fontFamily": font},
                                    "fields": "fontFamily",
                                }
                            }
                        )
        self._change(ident, requests)
        return ok(clean({"colors": colors, "font": font}))

    # ── text ─────────────────────────────────────────────────────────

    def set_text(
        self,
        presentation: str,
        element: str,
        text: Any,
        slide: Optional[int] = None,
        numbered: bool = False,
    ) -> Result:
        """Replace what an element says. A list becomes bullets."""
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES)
        item, _page = self._element(deck, element, slide)
        if "shape" not in item:
            raise ValueError(f"A {part.kind_of(item)} holds no text of its own.")
        old = part.read_text(item["shape"].get("text"))
        self._change(
            ident,
            part.text_requests(
                item["objectId"], text, replace=bool(old), numbered=numbered
            ),
        )
        return ok({"element": item["objectId"], "before": old})

    def add_text(
        self,
        presentation: str,
        slide: int,
        text: Any,
        left: float,
        top: float,
        width: float,
        height: float,
        font_size: Optional[float] = None,
        bold: Optional[bool] = None,
        color: Optional[str] = None,
        font: Optional[str] = None,
        align: Optional[str] = None,
    ) -> Result:
        ident = self._file_id(presentation)
        deck = self._get(ident, "pageSize,slides.objectId")
        page = self._slide(deck, slide)
        box = {"left": left, "top": top, "width": width, "height": height}
        name = new_id()
        requests = [
            {
                "createShape": {
                    "objectId": name,
                    "shapeType": "TEXT_BOX",
                    "elementProperties": part.placed(
                        page["objectId"], box, part.page_size(deck)
                    ),
                }
            },
            *part.text_requests(name, text),
        ]
        look = {"font_size": font_size, "bold": bold, "color": color, "font": font}
        requests += self._style_requests(name, {**look, "align": align})
        self._change(ident, requests)
        return ok({"element": name})

    @staticmethod
    def _style_requests(
        target: str, look: Dict[str, Any], cell: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        out = []
        for name, (style, fields) in (
            ("updateTextStyle", part.text_style(look)),
            ("updateParagraphStyle", part.paragraph_style(look)),
        ):
            if fields:
                out.append(
                    {
                        name: {
                            "objectId": target,
                            **(cell or {}),
                            "textRange": {"type": "ALL"},
                            "style": style,
                            "fields": ",".join(fields),
                        }
                    }
                )
        return out

    def format_text(
        self,
        presentation: str,
        element: str,
        slide: Optional[int] = None,
        only: Optional[str] = None,
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        underline: Optional[bool] = None,
        strikethrough: Optional[bool] = None,
        font: Optional[str] = None,
        font_size: Optional[float] = None,
        color: Optional[str] = None,
        highlight: Optional[str] = None,
        link: Optional[str] = None,
        align: Optional[str] = None,
        line_spacing: Optional[float] = None,
    ) -> Result:
        """Style all of an element's text, or only some words in it."""
        look = {
            "bold": bold,
            "italic": italic,
            "underline": underline,
            "strikethrough": strikethrough,
            "font": font,
            "font_size": font_size,
            "color": color,
            "highlight": highlight,
            "link": link,
            "align": align,
            "line_spacing": line_spacing,
        }
        requests = self._style_requests("x", look)
        if not requests:
            raise ValueError("Give at least one style.")
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES)
        item, _page = self._element(deck, element, slide)
        cells = _written(item)
        if not cells:
            raise ValueError("This element has no text yet.")
        out = []
        for cell in cells:
            ranges = [{"type": "ALL"}]
            if only:
                ranges = _ranges(_content(item, cell), only)
            for span in ranges:
                for request in self._style_requests(item["objectId"], look, cell):
                    next(iter(request.values()))["textRange"] = span
                    out.append(request)
        if not out:
            raise ValueError(f"The text does not contain '{only}'.")
        self._change(ident, out)
        return ok({"element": item["objectId"], "changed": len(out)})

    def replace_text(
        self,
        presentation: str,
        find: str,
        replacement: str,
        slides: Optional[List[int]] = None,
        match_case: bool = False,
    ) -> Result:
        if not find:
            raise ValueError("Say what to replace.")
        ident = self._file_id(presentation)
        pages = None
        if listed(slides):
            deck = self._get(ident, "slides.objectId")
            pages = [s["objectId"] for s in self._slides(deck, slides)]
        reply = self._change(
            ident,
            [
                {
                    "replaceAllText": clean(
                        {
                            "containsText": {"text": find, "matchCase": match_case},
                            "pageObjectIds": pages,
                        }
                    )
                    | {"replaceText": replacement}
                }
            ],
        )[0]
        done = (reply.get("replaceAllText") or {}).get("occurrencesChanged") or 0
        return ok({"replaced": done})

    def fill_template(
        self,
        presentation: str,
        values: Optional[Dict[str, Any]] = None,
        images: Optional[Dict[str, str]] = None,
        copy_as: Optional[str] = None,
        folder: Optional[str] = None,
    ) -> Result:
        """Put values and pictures where the deck says ``{{name}}``."""
        if not values and not images:
            raise ValueError("Give values or images.")
        ident = self._file_id(presentation)
        out: Dict[str, Any] = {}
        if copy_as:
            made = self._copy_file(ident, copy_as, folder)
            if "error" in made:
                return made
            ident = made["result"]["id"]
            out = {"id": ident, "link": made["result"].get("link")}

        def tag(name: str) -> str:
            return name if "{" in name else "{{" + name + "}}"

        def fill(links: Dict[str, str]) -> List[Dict[str, Any]]:
            requests: List[Dict[str, Any]] = [
                {
                    "replaceAllShapesWithImage": {
                        "containsText": {"text": tag(k), "matchCase": True},
                        "imageUrl": links[v],
                        "imageReplaceMethod": "CENTER_INSIDE",
                    }
                }
                for k, v in (images or {}).items()
            ]
            requests += [
                {
                    "replaceAllText": {
                        "containsText": {"text": tag(k), "matchCase": True},
                        "replaceText": str(v),
                    }
                }
                for k, v in (values or {}).items()
            ]
            return self._change(ident, requests)

        try:
            replies = self._with_pictures(list((images or {}).values()), fill)
        except ValueError as e:
            if copy_as:
                raise ValueError(f"The copy {out['link']} is not filled: {e}") from None
            raise
        names = [*(images or {}), *(values or {})]
        counts = {
            n: (next(iter(r.values()), {}) if r else {}).get("occurrencesChanged", 0)
            for n, r in zip(names, replies)
        }
        out["filled"] = counts
        missing = [n for n, c in counts.items() if not c]
        if missing:
            out["note"] = f"Not found in the presentation: {', '.join(missing)}."
        return ok(out)

    # ── elements ─────────────────────────────────────────────────────

    def add_image(
        self,
        presentation: str,
        slide: int,
        image: str,
        left: float = 10,
        top: float = 20,
        width: float = 80,
        height: float = 70,
        alt_text: Optional[str] = None,
    ) -> Result:
        """A picture inside a box; it keeps its proportions."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "pageSize,slides.objectId")
        page = self._slide(deck, slide)
        box = {"left": left, "top": top, "width": width, "height": height}
        name = new_id()

        def insert(links: Dict[str, str]) -> None:
            requests: List[Dict[str, Any]] = [
                {
                    "createImage": {
                        "objectId": name,
                        "url": links[image],
                        "elementProperties": part.placed(
                            page["objectId"], box, part.page_size(deck)
                        ),
                    }
                }
            ]
            if alt_text:
                requests.append(_alt(name, alt_text))
            self._change(ident, requests)

        self._with_pictures([image], insert)
        return ok({"element": name})

    def replace_image(
        self,
        presentation: str,
        element: str,
        image: str,
        slide: Optional[int] = None,
        crop: bool = False,
    ) -> Result:
        """Another picture in the same place."""
        ident = self._file_id(presentation)
        item, _page = self._element(self._get(ident, _SLIDES), element, slide)
        if "image" not in item:
            raise ValueError(f"This is a {part.kind_of(item)}, not an image.")
        self._with_pictures(
            [image],
            lambda links: self._change(
                ident,
                [
                    {
                        "replaceImage": {
                            "imageObjectId": item["objectId"],
                            "url": links[image],
                            "imageReplaceMethod": "CENTER_CROP"
                            if crop
                            else "CENTER_INSIDE",
                        }
                    }
                ],
            ),
        )
        return ok({"element": item["objectId"]})

    def add_shape(
        self,
        presentation: str,
        slide: int,
        shape: str,
        left: float,
        top: float,
        width: float,
        height: float,
        text: Optional[str] = None,
        fill: Optional[str] = None,
        outline: Optional[str] = None,
        color: Optional[str] = None,
        font_size: Optional[float] = None,
    ) -> Result:
        ident = self._file_id(presentation)
        deck = self._get(ident, "pageSize,slides.objectId")
        page = self._slide(deck, slide)
        kind = pick_word(shape, _SHAPES, "shape")
        name = new_id()
        box = {"left": left, "top": top, "width": width, "height": height}
        requests: List[Dict[str, Any]] = [
            {
                "createShape": {
                    "objectId": name,
                    "shapeType": kind,
                    "elementProperties": part.placed(
                        page["objectId"], box, part.page_size(deck)
                    ),
                }
            }
        ]
        requests += self._shape_look(name, fill, outline)
        if text:
            requests += part.text_requests(name, text)
            requests += self._style_requests(
                name, {"color": color, "font_size": font_size, "align": "center"}
            )
        self._change(ident, requests)
        return ok({"element": name})

    @staticmethod
    def _shape_look(
        target: str,
        fill: Optional[str] = None,
        outline: Optional[str] = None,
        outline_width: Optional[float] = None,
        opacity: Optional[float] = None,
        vertical_align: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        look: Dict[str, Any] = {}
        fields = []
        if fill == "none":
            look["shapeBackgroundFill"] = {"propertyState": "NOT_RENDERED"}
            fields.append("shapeBackgroundFill.propertyState")
        elif fill:
            look["shapeBackgroundFill"] = part.solid(fill, opacity)
            fields += [
                f"shapeBackgroundFill.solidFill.{k}"
                for k in look["shapeBackgroundFill"]["solidFill"]
            ]
        line: Dict[str, Any] = {}
        if outline == "none":
            line["propertyState"] = "NOT_RENDERED"
        elif outline:
            line["outlineFill"] = part.solid(outline)
        if outline_width:
            line["weight"] = part.points(outline_width)
        if line:
            look["outline"] = line
            names = {"outlineFill": "outlineFill.solidFill.color"}
            fields += [f"outline.{names.get(k, k)}" for k in line]
        if vertical_align:
            look["contentAlignment"] = pick_word(
                vertical_align, _VERTICAL, "vertical_align"
            )
            fields.append("contentAlignment")
        if not fields:
            return []
        return [
            {
                "updateShapeProperties": {
                    "objectId": target,
                    "shapeProperties": look,
                    "fields": ",".join(fields),
                }
            }
        ]

    def add_line(
        self,
        presentation: str,
        slide: int,
        from_left: float,
        from_top: float,
        to_left: float,
        to_top: float,
        color: Optional[str] = None,
        thickness: Optional[float] = None,
        dash: Optional[str] = None,
        arrow: bool = False,
    ) -> Result:
        """A straight line or arrow from one point to another."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "pageSize,slides.objectId")
        page = self._slide(deck, slide)
        size = part.page_size(deck)
        wide = size[0] * (float(to_left) - float(from_left)) / 100
        high = size[1] * (float(to_top) - float(from_top)) / 100
        if not wide and not high:
            raise ValueError("The line has no length.")
        name = new_id()
        look: Dict[str, Any] = {}
        fields = []
        if color:
            look["lineFill"] = part.solid(color)
            fields.append("lineFill.solidFill.color")
        if thickness:
            look["weight"] = part.points(thickness)
            fields.append("weight")
        if dash:
            look["dashStyle"] = pick_word(dash, _DASHES, "dash")
            fields.append("dashStyle")
        if arrow:
            look["endArrow"] = "FILL_ARROW"
            fields.append("endArrow")
        requests: List[Dict[str, Any]] = [
            {
                "createLine": {
                    "objectId": name,
                    "category": "STRAIGHT",
                    "elementProperties": {
                        "pageObjectId": page["objectId"],
                        "size": {
                            "width": {"magnitude": abs(round(wide)), "unit": "EMU"},
                            "height": {"magnitude": abs(round(high)), "unit": "EMU"},
                        },
                        # A line that goes left or up is mirrored.
                        "transform": {
                            "scaleX": -1 if wide < 0 else 1,
                            "scaleY": -1 if high < 0 else 1,
                            "translateX": round(size[0] * float(from_left) / 100),
                            "translateY": round(size[1] * float(from_top) / 100),
                            "unit": "EMU",
                        },
                    },
                }
            }
        ]
        if fields:
            requests.append(
                {
                    "updateLineProperties": {
                        "objectId": name,
                        "lineProperties": look,
                        "fields": ",".join(fields),
                    }
                }
            )
        self._change(ident, requests)
        return ok({"element": name})

    def add_video(
        self,
        presentation: str,
        slide: int,
        video: str,
        left: float = 15,
        top: float = 20,
        width: float = 70,
        height: float = 70,
        autoplay: bool = False,
    ) -> Result:
        """A YouTube video, or a video file in the user's Drive."""
        text = str(video).strip()
        found = re.search(
            r"(?:youtu\.be/|[?&]v=|/shorts/|/embed/)([\w-]{11})", text
        ) or re.fullmatch(r"([\w-]{11})", text)
        source, name_ = ("YOUTUBE", found[1]) if found else ("DRIVE", "")
        if not found:
            drive = re.search(r"/d/([\w-]{20,})|^([\w-]{25,})$", text)
            if not drive:
                raise ValueError("Give a YouTube link, or the link of a Drive video.")
            name_ = drive[1] or drive[2]
        ident = self._file_id(presentation)
        deck = self._get(ident, "pageSize,slides.objectId")
        page = self._slide(deck, slide)
        name = new_id()
        box = {"left": left, "top": top, "width": width, "height": height}
        requests: List[Dict[str, Any]] = [
            {
                "createVideo": {
                    "objectId": name,
                    "source": source,
                    "id": name_,
                    "elementProperties": part.placed(
                        page["objectId"], box, part.page_size(deck)
                    ),
                }
            }
        ]
        if autoplay:
            requests.append(
                {
                    "updateVideoProperties": {
                        "objectId": name,
                        "videoProperties": {"autoPlay": True},
                        "fields": "autoPlay",
                    }
                }
            )
        self._change(ident, requests)
        return ok({"element": name})

    def move_element(
        self,
        presentation: str,
        element: str,
        slide: Optional[int] = None,
        left: Optional[float] = None,
        top: Optional[float] = None,
        width: Optional[float] = None,
        height: Optional[float] = None,
    ) -> Result:
        """Move or resize; what is left out stays as it is."""
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES)
        item, _page = self._element(deck, element, slide)
        size = part.page_size(deck)
        wanted = {
            k: v
            for k, v in (
                ("left", left),
                ("top", top),
                ("width", width),
                ("height", height),
            )
            if v is not None
        }
        if not wanted:
            raise ValueError("Give a new place or size.")
        resized = bool({"width", "height"} & set(wanted))
        if resized and part.kind_of(item) == "group":
            raise ValueError("A group can be moved here, but not resized.")
        box = {**part.box_of(item, size), **wanted}
        if not resized:  # keeps the scale and the turn
            old = item.get("transform") or {}
            transform = {
                "scaleX": old.get("scaleX", 0 if old.get("shearX") else 1),
                "scaleY": old.get("scaleY", 0 if old.get("shearY") else 1),
                "shearX": old.get("shearX", 0),
                "shearY": old.get("shearY", 0),
                "translateX": size[0] * float(box["left"]) / 100,
                "translateY": size[1] * float(box["top"]) / 100,
                "unit": "EMU",
            }
        else:
            transform = part.moved(item, box, size)
        self._change(
            ident,
            [
                {
                    "updatePageElementTransform": {
                        "objectId": item["objectId"],
                        "applyMode": "ABSOLUTE",
                        "transform": transform,
                    }
                }
            ],
        )
        return ok({"element": item["objectId"], **box})

    def style_element(
        self,
        presentation: str,
        element: str,
        slide: Optional[int] = None,
        fill: Optional[str] = None,
        opacity: Optional[float] = None,
        outline: Optional[str] = None,
        outline_width: Optional[float] = None,
        vertical_align: Optional[str] = None,
        alt_text: Optional[str] = None,
        layer: Optional[str] = None,
    ) -> Result:
        ident = self._file_id(presentation)
        item, _page = self._element(self._get(ident, _SLIDES), element, slide)
        target, kind = item["objectId"], part.kind_of(item)
        requests: List[Dict[str, Any]] = []
        if opacity is not None and not fill:
            raise ValueError("opacity needs fill.")
        if fill or outline or outline_width or vertical_align:
            if "shape" in item:
                requests += self._shape_look(
                    target, fill, outline, outline_width, opacity, vertical_align
                )
            elif "image" in item and not fill and not vertical_align:
                line: Dict[str, Any] = {}
                fields = []
                if outline:
                    line["outlineFill"] = part.solid(outline)
                    fields.append("outline.outlineFill.solidFill.color")
                if outline_width:
                    line["weight"] = part.points(outline_width)
                    fields.append("outline.weight")
                requests.append(
                    {
                        "updateImageProperties": {
                            "objectId": target,
                            "imageProperties": {"outline": line},
                            "fields": ",".join(fields),
                        }
                    }
                )
            else:
                raise ValueError(f"A {kind} cannot be styled like this.")
        if alt_text:
            requests.append(_alt(target, alt_text))
        if layer:
            requests.append(
                {
                    "updatePageElementsZOrder": {
                        "pageElementObjectIds": [target],
                        "operation": pick_word(layer, _ORDER, "layer"),
                    }
                }
            )
        if not requests:
            raise ValueError("Give at least one thing to change.")
        self._change(ident, requests)
        return ok({"element": target})

    def delete_elements(self, presentation: str, elements: List[str]) -> Result:
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES)
        gone = [self._element(deck, e)[0]["objectId"] for e in listed(elements)]
        if not gone:
            raise ValueError("Give at least one element id.")
        self._change(ident, [{"deleteObject": {"objectId": i}} for i in gone])
        return ok({"deleted": len(gone)})

    def group_elements(
        self, presentation: str, elements: List[str], ungroup: bool = False
    ) -> Result:
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES)
        ids = [self._element(deck, e)[0]["objectId"] for e in listed(elements)]
        if ungroup:
            self._change(ident, [{"ungroupObjects": {"objectIds": ids}}])
            return ok({"ungrouped": len(ids)})
        if len(ids) < 2:
            raise ValueError("A group needs at least two elements.")
        name = new_id()
        self._change(
            ident, [{"groupObjects": {"childrenObjectIds": ids, "groupObjectId": name}}]
        )
        return ok({"group": name})

    # ── tables ───────────────────────────────────────────────────────

    @staticmethod
    def _table_requests(
        slide: str, rows: Any, box: Dict[str, Any], page: Tuple[float, float]
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """A table with its texts; the first row is the heading, in bold."""
        cells = [listed(r) for r in listed(rows)]
        width = max((len(r) for r in cells), default=0)
        if not cells or not width:
            raise ValueError("A table needs rows of cells.")
        if len(cells) > 75 or width > 20:
            raise ValueError("A table on a slide has at most 75 rows and 20 columns.")
        name = new_id("t")
        out: List[Dict[str, Any]] = [
            {
                "createTable": {
                    "objectId": name,
                    "rows": len(cells),
                    "columns": width,
                    "elementProperties": part.placed(slide, box, page),
                }
            }
        ]
        size = 14 if len(cells) <= 6 else 12 if len(cells) <= 10 else 9
        for r, row in enumerate(cells):
            for c, value in enumerate(row):
                texts = part.text_requests(
                    name, "" if value is None else str(value), cell=(r, c)
                )
                if not texts:
                    continue
                style = {
                    "fontSize": part.points(size),
                    **({"bold": True} if not r else {}),
                }
                texts.insert(
                    1,
                    {
                        "updateTextStyle": {
                            "objectId": name,
                            "cellLocation": {"rowIndex": r, "columnIndex": c},
                            "textRange": {"type": "ALL"},
                            "style": style,
                            "fields": ",".join(style),
                        }
                    },
                )
                out += texts
        return name, out

    def add_table(
        self,
        presentation: str,
        slide: int,
        rows: List[List[Any]],
        left: float = 4,
        top: float = 22,
        width: float = 92,
        height: float = 60,
    ) -> Result:
        ident = self._file_id(presentation)
        deck = self._get(ident, "pageSize,slides.objectId")
        page = self._slide(deck, slide)
        box = {"left": left, "top": top, "width": width, "height": height}
        name, requests = self._table_requests(
            page["objectId"], rows, box, part.page_size(deck)
        )
        self._change(ident, requests)
        return ok({"element": name})

    def _table(
        self, ident: str, element: str, slide: Any
    ) -> Tuple[Dict[str, Any], int, int]:
        item, _page = self._element(self._get(ident, _SLIDES), element, slide)
        if "table" not in item:
            raise ValueError(f"This is a {part.kind_of(item)}, not a table.")
        table = item["table"]
        return item, int(table.get("rows") or 0), int(table.get("columns") or 0)

    def update_table(
        self,
        presentation: str,
        element: str,
        cells: List[Dict[str, Any]],
        slide: Optional[int] = None,
    ) -> Result:
        """Write single cells: ``{row, column, text}``, counted from 1."""
        ident = self._file_id(presentation)
        item, high, wide = self._table(ident, element, slide)
        old = part.table_rows(item["table"])
        requests: List[Dict[str, Any]] = []
        for cell in listed(cells):
            r, c = int(cell.get("row") or 0) - 1, int(cell.get("column") or 0) - 1
            if not (0 <= r < high and 0 <= c < wide):
                raise ValueError(
                    f"There is no row {r + 1}, column {c + 1}. The table has {high} rows "
                    f"and {wide} columns."
                )
            before = old[r][c] if r < len(old) and c < len(old[r]) else ""
            requests += part.text_requests(
                item["objectId"],
                cell.get("text") if cell.get("text") is not None else "",
                cell=(r, c),
                replace=bool(before),
            )
        if not listed(cells):
            raise ValueError("Give at least one cell.")
        self._change(ident, requests)
        return ok({"cells": len(listed(cells))})

    def change_table_size(
        self,
        presentation: str,
        element: str,
        slide: Optional[int] = None,
        add_rows: int = 0,
        add_columns: int = 0,
        after: Optional[int] = None,
        delete_rows: Optional[List[int]] = None,
        delete_columns: Optional[List[int]] = None,
    ) -> Result:
        """Add rows or columns after a place, or take some away."""
        ident = self._file_id(presentation)
        item, high, wide = self._table(ident, element, slide)
        name = item["objectId"]
        requests: List[Dict[str, Any]] = []
        for count, most, kind in (
            (add_rows, high, "row"),
            (add_columns, wide, "column"),
        ):
            if count:
                if not 1 <= int(count) <= 20:
                    raise ValueError("Add 1 to 20 at a time.")
                place = most if after is None else int(after)
                if not 0 <= place <= most:
                    raise ValueError(f"after is between 0 and {most}.")
                spot = {
                    "rowIndex": 0,
                    "columnIndex": 0,
                    f"{kind}Index": max(place - 1, 0),
                }
                requests.append(
                    {
                        "insertTableRows" if kind == "row" else "insertTableColumns": {
                            "tableObjectId": name,
                            "cellLocation": spot,
                            "number": int(count),
                            "insertBelow" if kind == "row" else "insertRight": place
                            > 0,
                        }
                    }
                )
        for numbers, most, kind in (
            (delete_rows, high, "row"),
            (delete_columns, wide, "column"),
        ):
            # From the end, so the numbers before stay right.
            for number in sorted({int(n) for n in listed(numbers)}, reverse=True):
                if not 1 <= number <= most:
                    raise ValueError(f"There is no {kind} {number}.")
                requests.append(
                    {
                        "deleteTableRow" if kind == "row" else "deleteTableColumn": {
                            "tableObjectId": name,
                            "cellLocation": {
                                "rowIndex": 0,
                                "columnIndex": 0,
                                f"{kind}Index": number - 1,
                            },
                        }
                    }
                )
        if not requests:
            raise ValueError("Say what to add or delete.")
        self._change(ident, requests)
        return ok(
            {
                "rows": high + int(add_rows) - len(set(listed(delete_rows))),
                "columns": wide + int(add_columns) - len(set(listed(delete_columns))),
            }
        )

    def format_table(
        self,
        presentation: str,
        element: str,
        slide: Optional[int] = None,
        rows: Optional[List[int]] = None,
        columns: Optional[List[int]] = None,
        fill: Optional[str] = None,
        color: Optional[str] = None,
        bold: Optional[bool] = None,
        font_size: Optional[float] = None,
        align: Optional[str] = None,
        vertical_align: Optional[str] = None,
    ) -> Result:
        """Style whole rows or columns, or the table."""
        ident = self._file_id(presentation)
        item, high, wide = self._table(ident, element, slide)
        name = item["objectId"]
        lines = [int(r) - 1 for r in listed(rows)] or list(range(high))
        stacks = [int(c) - 1 for c in listed(columns)] or list(range(wide))
        if any(not 0 <= r < high for r in lines) or any(
            not 0 <= c < wide for c in stacks
        ):
            raise ValueError(f"The table has {high} rows and {wide} columns.")
        old = part.table_rows(item["table"])
        look = {"color": color, "bold": bold, "font_size": font_size, "align": align}
        cell_look: Dict[str, Any] = {}
        fields = []
        if fill:
            cell_look["tableCellBackgroundFill"] = part.solid(fill)
            fields.append("tableCellBackgroundFill.solidFill.color")
        if vertical_align:
            cell_look["contentAlignment"] = pick_word(
                vertical_align, _VERTICAL, "vertical_align"
            )
            fields.append("contentAlignment")
        requests: List[Dict[str, Any]] = []
        for r in lines:
            for c in stacks:
                spot = {"rowIndex": r, "columnIndex": c}
                if fields:
                    requests.append(
                        {
                            "updateTableCellProperties": {
                                "objectId": name,
                                "tableRange": {
                                    "location": spot,
                                    "rowSpan": 1,
                                    "columnSpan": 1,
                                },
                                "tableCellProperties": cell_look,
                                "fields": ",".join(fields),
                            }
                        }
                    )
                if r < len(old) and c < len(old[r]) and old[r][c]:
                    requests += self._style_requests(name, look, {"cellLocation": spot})
        if not requests:
            raise ValueError("Give at least one style.")
        self._change(ident, requests)
        return ok({"cells": len(lines) * len(stacks)})

    # ── charts from Google Sheets ────────────────────────────────────

    @staticmethod
    def _chart_request(
        slide: str,
        chart: Dict[str, Any],
        box: Dict[str, Any],
        page: Tuple[float, float],
    ) -> Dict[str, Any]:
        found = re.search(r"/d/([\w-]{20,})", str(chart.get("spreadsheet")))
        book = found[1] if found else str(chart.get("spreadsheet") or "").strip()
        if not book or chart.get("chart_id") in (None, ""):
            raise ValueError("A chart needs spreadsheet (link or id) and chart_id.")
        return {
            "createSheetsChart": {
                "objectId": new_id(),
                "spreadsheetId": book,
                "chartId": int(chart["chart_id"]),
                "linkingMode": "NOT_LINKED_IMAGE"
                if chart.get("linked") is False
                else "LINKED",
                "elementProperties": part.placed(slide, box, page),
            }
        }

    def add_chart(
        self,
        presentation: str,
        slide: int,
        spreadsheet: str,
        chart_id: int,
        left: float = 10,
        top: float = 20,
        width: float = 80,
        height: float = 70,
        linked: bool = True,
    ) -> Result:
        """A chart of a Google spreadsheet; a linked one can be refreshed."""
        ident = self._file_id(presentation)
        deck = self._get(ident, "pageSize,slides.objectId")
        page = self._slide(deck, slide)
        request = self._chart_request(
            page["objectId"],
            {"spreadsheet": spreadsheet, "chart_id": chart_id, "linked": linked},
            {"left": left, "top": top, "width": width, "height": height},
            part.page_size(deck),
        )
        self._change(ident, [request])
        return ok({"element": request["createSheetsChart"]["objectId"]})

    def refresh_charts(self, presentation: str) -> Result:
        """Bring every linked chart up to date."""
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES)
        charts = [
            item["objectId"]
            for slide in deck.get("slides") or []
            for item in part.walk(slide.get("pageElements"))
            if "sheetsChart" in item
        ]
        self._change(ident, [{"refreshSheetsChart": {"objectId": i}} for i in charts])
        return ok({"refreshed": len(charts)})

    # ── comments ─────────────────────────────────────────────────────

    def list_comments(
        self, presentation: str, include_resolved: bool = False
    ) -> Result:
        deck = self._get(
            self._file_id(presentation),
            "comments,slides(objectId,commentAnchors)",
            commentsViewMode="COMMENTS_VIEW_MODE_INCLUDED",
        )
        where = {
            a.get("anchorId"): number
            for number, slide in enumerate(deck.get("slides") or [], 1)
            for a in slide.get("commentAnchors") or []
        }

        def post(item: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "by": (item.get("author") or {}).get("displayName"),
                "text": item.get("content"),
                "at": item.get("createTime"),
                "assigned_to": item.get("assigneeEmail"),
            }

        return ok(
            {
                "comments": [
                    compact(
                        {
                            "id": c.get("commentId"),
                            "slide": where.get(c.get("anchorId")),
                            "about": c.get("plainTextQuote"),
                            "resolved": c.get("status") == "RESOLVED" or None,
                            **post(c.get("headPost") or {}),
                            "replies": [
                                post(r)
                                for r in c.get("replies") or []
                                if not r.get("deleted")
                            ],
                        }
                    )
                    for c in deck.get("comments") or []
                    if include_resolved or c.get("status") != "RESOLVED"
                ]
            }
        )

    def add_comment(
        self,
        presentation: str,
        slide: int,
        text: str,
        element: Optional[str] = None,
        assign_to: Optional[str] = None,
    ) -> Result:
        """Comment on a slide, or on one element of it."""
        ident = self._file_id(presentation)
        deck = self._get(ident, _SLIDES if element else "slides.objectId")
        target = (
            self._element(deck, element, slide)[0]
            if element
            else self._slide(deck, slide)
        )
        reply = self._change(
            ident,
            [
                {
                    "insertComment": clean(
                        {
                            "objectId": target["objectId"],
                            "content": text,
                            "assigneeEmailAddress": assign_to,
                        }
                    )
                }
            ],
        )[0]
        thread = (reply.get("insertComment") or {}).get("commentThread") or {}
        return ok({"comment_id": thread.get("commentId")})

    def reply_comment(
        self,
        presentation: str,
        comment_id: str,
        text: Optional[str] = None,
        resolve: Optional[bool] = None,
    ) -> Result:
        """Answer a comment, and close or reopen it."""
        if not text and resolve is None:
            raise ValueError("Give a text, or resolve.")
        action = {True: "RESOLVE", False: "REOPEN", None: None}[resolve]
        self._change(
            self._file_id(presentation),
            [
                {
                    "addCommentReply": {
                        "commentId": comment_id,
                        "post": clean({"content": text, "commentAction": action}),
                    }
                }
            ],
        )
        return ok(clean({"comment_id": comment_id, "resolved": resolve}))

    def delete_comment(self, presentation: str, comment_id: str) -> Result:
        self._change(
            self._file_id(presentation), [{"deleteComment": {"commentId": comment_id}}]
        )
        return ok({"deleted": comment_id})


# ── small helpers ───────────────────────────────────────────────────────

_WHOLE = {"left": 4, "top": 5, "width": 92, "height": 90}
_THEME_WORDS = {
    "text": "DARK1",
    "background": "LIGHT1",
    "text2": "DARK2",
    "background2": "LIGHT2",
    "accent": "ACCENT1",
    "accent1": "ACCENT1",
    "link": "HYPERLINK",
}


def _is_picture(value: Any) -> bool:
    text = str(value or "").lower()
    return text.startswith(("http://", "https://")) or text.endswith(
        (".png", ".jpg", ".jpeg", ".gif")
    )


def _alt(target: str, text: str) -> Dict[str, Any]:
    return {"updatePageElementAltText": {"objectId": target, "description": text}}


def _written(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Where an element has text: once for a shape, per cell for a table."""
    if "shape" in item:
        return [{}] if part.read_text(item["shape"].get("text")) else []
    if "table" not in item:
        return []
    return [
        {"cellLocation": {"rowIndex": r, "columnIndex": c}}
        for r, row in enumerate(part.table_rows(item["table"]))
        for c, text in enumerate(row)
        if text
    ]


def _content(item: Dict[str, Any], cell: Dict[str, Any]) -> Dict[str, Any]:
    spot = cell.get("cellLocation")
    if not spot:
        return item["shape"].get("text") or {}
    row = item["table"]["tableRows"][spot["rowIndex"]]
    return row["tableCells"][spot["columnIndex"]].get("text") or {}


def _ranges(content: Dict[str, Any], words: str) -> List[Dict[str, Any]]:
    """Every place where the words stand, in Google's counting."""
    text = ""
    for piece in content.get("textElements") or []:
        if "textRun" in piece:
            text += piece["textRun"].get("content") or ""
        elif "autoText" in piece:  # a slide number: one place, whatever it shows
            text += " " * (piece.get("endIndex", 0) - piece.get("startIndex", 0))
    return [
        {
            "type": "FIXED_RANGE",
            "startIndex": part.units(text[: m.start()]),
            "endIndex": part.units(text[: m.end()]),
        }
        for m in re.finditer(re.escape(words), text, re.IGNORECASE)
    ]
