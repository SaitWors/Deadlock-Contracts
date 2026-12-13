"""Public dossier artwork. Only the active design leaves the owner's studio."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Response
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ArchiveCard, PublicProfile
from .archive import image_bytes
from .archive_packs import profile_cards

ASSETS = Path(__file__).resolve().parents[1] / "static" / "assets"
COVERS = {"eclipse": "eclipse.webp", "uptown": "uptown_02.webp",
          "park": "central_park_01.webp", "skyline": "header_city.webp"}
MEDIA_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                 "X-Robots-Tag": "noindex, noarchive"}


class Appearance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    accent: str = Field(default="#b9deb0", pattern=r"^#[0-9a-fA-F]{6}$")
    ink: str = Field(default="#182520", pattern=r"^#[0-9a-fA-F]{6}$")
    cover: Literal["eclipse", "uptown", "park", "skyline", "upload", "card", "plain"] = "eclipse"
    position: int = Field(default=46, ge=0, le=100)
    shade: int = Field(default=8, ge=0, le=80)
    height: Literal["compact", "wide", "cinema"] = "wide"
    effect: Literal["none", "dust", "rain", "snow"] = "dust"
    avatar: Literal["steam", "upload", "card", "initials"] = "steam"
    shape: Literal["circle", "square", "arch"] = "circle"
    frame: Literal["orbit", "rays", "double", "none"] = "orbit"
    font: Literal["poster", "sans", "serif", "mono"] = "poster"
    layout: Literal["right", "left", "column"] = "right"
    gallery: Literal["row", "fan", "focus"] = "fan"


class Look(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=24)
    appearance: Appearance


def appearance_of(profile: PublicProfile) -> Appearance:
    saved = (profile.design or {}).get("appearance")
    if saved:
        return Appearance.model_validate(saved)
    if profile.theme == "NOIR":
        return Appearance(cover="skyline", accent="#e6c187", ink="#292724", effect="rain", frame="double")
    if profile.theme == "SIGNAL":
        return Appearance(cover="uptown", accent="#98c9f9", ink="#182637", effect="snow", shape="arch")
    return Appearance()


def apply_design(profile: PublicProfile, appearance: Appearance | None, looks: list[Look] | None,
                 avatar_image: str | None, cover_image: str | None) -> None:
    design = dict(profile.design or {})
    if appearance is not None:
        design["appearance"] = appearance.model_dump()
    if looks is not None:
        design["looks"] = [look.model_dump() for look in looks]
    # None preserves a previous upload. An empty string explicitly removes it.
    for kind, encoded in (("avatar", avatar_image), ("cover", cover_image)):
        if encoded is not None:
            setattr(profile, kind + "_data", image_bytes(encoded) if encoded else None)
            design[kind] = bool(encoded)
        if getattr(appearance or appearance_of(profile), kind) == "upload" and not design.get(kind):
            raise HTTPException(422, "Загрузите изображение / Upload an image first")
    if design:
        profile.design = design
    profile.design_revision = (profile.design_revision or 0) + 1


def presentation(profile: PublicProfile, *, private: bool) -> dict:
    appearance = appearance_of(profile)
    design = profile.design or {}
    fields = {"appearance": appearance.model_dump()}
    if private:
        fields.update(looks=design.get("looks", []), design_revision=profile.design_revision or 0)
    prefix = "/api/profile" if private else f"/api/public/profiles/{profile.slug}"
    for kind in ("cover", "avatar"):
        if design.get(kind) and (private or getattr(appearance, kind) == "upload"):
            fields[kind + "_url"] = f"{prefix}/media/{kind}?r={profile.design_revision}"
    return fields


def media(profile: PublicProfile | None, kind: str, *, private: bool) -> Response:
    if profile and (private or getattr(appearance_of(profile), kind) == "upload"):
        data = getattr(profile, kind + "_data")
        if data:
            return Response(data, media_type="image/webp", headers=MEDIA_HEADERS)
    raise HTTPException(404, "Image not found")


def _label(draw, text, x, baseline, width, size, color, *, minimum=20):
    # The two bundled Jost subsets have complementary glyphs.
    fonts = {}
    for script in ("latin", "cyrillic"):
        try:
            font = ImageFont.truetype(ASSETS / "city-fonts" / f"jost-{script}.woff2", size)
            font.set_variation_by_axes([650])
        except OSError:  # FreeType without a WOFF2 decoder
            font = ImageFont.load_default(size=size)
        fonts[script] = font
    glyphs = [(char, fonts["cyrillic" if "\u0400" <= char <= "\u04ff" else "latin"]) for char in text]
    length = sum(font.getlength(char) for char, font in glyphs)
    if length > width and size > minimum:
        return _label(draw, text, x, baseline, width, max(minimum, int(size * width / length)), color, minimum=minimum)
    right = x + width
    for char, font in glyphs:
        step = font.getlength(char)
        if length > width and x + step > right - size:
            draw.text((x, baseline), "...", font=fonts["latin"], anchor="ls", fill=color)
            break
        draw.text((x, baseline), char, font=font, anchor="ls", fill=color)
        x += step


def calling_card(db: Session, profile: PublicProfile, name: str) -> Response:
    """Render from current public slots only. Never fetch Steam or user-provided URLs."""
    appearance = appearance_of(profile)
    cards = profile_cards(db, profile.user_id, public_slug=profile.slug)["cards"]
    data = dict(db.execute(select(ArchiveCard.id, ArchiveCard.image_data).where(
        ArchiveCard.id.in_([card["id"] for card in cards]))).all()) if cards else {}
    first = data.get(cards[0]["id"]) if cards else None
    cover = appearance.cover
    if cover == "upload" and profile.cover_data:
        source = BytesIO(profile.cover_data)
    elif cover == "card" and first:
        source = BytesIO(first)
    else:
        source = ASSETS / "city" / COVERS.get(cover, COVERS["eclipse"])

    canvas = Image.new("RGB", (1280, 640), appearance.ink)
    canvas = Image.blend(canvas, Image.new("RGB", canvas.size, "#080c0f"), .84)
    if cover != "plain":
        with Image.open(source) as image:
            banner = ImageOps.fit(image.convert("RGB"), (1280, 398), centering=(.5, appearance.position / 100))
            canvas.paste(Image.blend(banner, canvas.crop((0, 0, 1280, 398)), appearance.shade / 100))
    draw = ImageDraw.Draw(canvas)
    accent = appearance.accent
    draw.rectangle((0, 398, 1280, 402), fill=accent)
    draw.rectangle((0, 32, 352, 88), fill="#101614")
    draw.rectangle((0, 32, 8, 88), fill=accent)
    _label(draw, "DEADLOCK CONTRACTS", 28, 70, 302, 26, "#fcf4da")
    avatar = profile.avatar_data if appearance.avatar == "upload" else first if appearance.avatar == "card" else None
    start = 56
    if avatar:
        with Image.open(BytesIO(avatar)) as image:
            portrait = ImageOps.fit(image.convert("RGB"), (136, 136))
        mask = Image.new("L", portrait.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 135, 135), radius=68 if appearance.shape == "circle" else 4, fill=255)
        canvas.paste(portrait, (52, 452), mask)
        start = 216
    # Draw back to front so slot one is always the focal point.
    for index in reversed(range(len(cards))):
        raw = data.get(cards[index]["id"])
        if not raw:
            continue
        with Image.open(BytesIO(raw)) as image:
            art = ImageOps.fit(image.convert("RGB"), (188, 282))
        mount = ImageOps.expand(art, 4, fill=accent).convert("RGBA")
        x, y = 1010 - 92 * (len(cards) - 1 - index), 256 + index * 12
        mount = mount.rotate(-6 * index, resample=Image.Resampling.BICUBIC, expand=True)
        canvas.paste(mount, (x, y), mount)
    width = (814 if cards else 1240) - start
    _label(draw, " ".join(name.split()), start, 518, width, 76, "#fcf4da", minimum=42)
    _label(draw, f"/u/{profile.slug}", start + 2, 577, width, 34, "#c8d3c9", minimum=16)
    draw.rectangle((0, 628, 1280, 640), fill=accent)
    output = BytesIO()
    canvas.save(output, "JPEG", quality=88)
    return Response(output.getvalue(), media_type="image/jpeg", headers=MEDIA_HEADERS)
