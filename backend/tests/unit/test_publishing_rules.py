"""Pure rules of publications (docs/phase-7/DESIGN.md section 5.8, docs/phase-8/DESIGN.md section 5): text,
prices in a text, addresses, moves, what an approval covers, and what may be published. Characters nobody sees
are built from their numbers."""

from __future__ import annotations

import itertools
import uuid
from dataclasses import replace
from decimal import Decimal

import pytest
from app.core.errors import Conflict
from app.domains.publishing import text
from app.domains.publishing.gate import InputFacts, PublishBlock, PublishFacts, publish_blocks
from app.domains.publishing.platforms import PLATFORMS, SocialPlatform, clean_post_url
from app.domains.publishing.prices import price_codes, with_prices
from app.domains.publishing.status import (
    PUBLICATION_MOVES,
    FileHash,
    Payload,
    PostPayload,
    PublicationStatus,
    Visibility,
    require_move,
)
from app.domains.stock.text import TextRejected

ZWJ, VS16, ZWSP, RLO, KEYCAP = (chr(n) for n in (0x200D, 0xFE0F, 0x200B, 0x202E, 0x20E3))
COUPLE = "\U0001f469" + ZWJ + "\U0001f33e"  # a woman farmer: two pictures and a joiner


# ---------------------------------------------------------------------- text
@pytest.mark.parametrize(
    "caption",
    [
        "Es kopi susu pagi ini \u2615",
        "Baris satu\n\nBaris dua",
        "Petani kopi " + COUPLE,
        "Cinta kopi \u2764" + VS16,
        "Nomor 1" + VS16 + KEYCAP + " di hati",
        "\U0001f44d\U0001f3fd mantap",
        "Belum ngopi? \U0001f642" + ZWJ + "\u2194" + VS16,  # a head that shakes
        "\u2139" + VS16 + " Buka jam 7 \u25fb" + VS16 + "\u25fc" + VS16,
    ],
)
def test_a_caption_with_emoji_is_kept_as_written(caption: str) -> None:
    assert text.clean_caption(caption) == caption


@pytest.mark.parametrize(
    "caption",
    [
        "Es" + ZWSP + "kopi",
        "Es " + RLO + "ipok",
        "Es" + ZWJ + "kopi",
        "Es kopi" + VS16,
        "\u2615" + ZWJ,
        ZWJ + "\u2615",
        "Es\x07kopi",
        "tag" + chr(0xE0062),
    ],
)
def test_a_caption_with_a_character_nobody_sees_is_refused(caption: str) -> None:
    with pytest.raises(TextRejected) as refused:
        text.clean_caption(caption)
    assert refused.value.code == "INVISIBLE_CHARACTER"


def test_a_caption_is_not_blank() -> None:
    with pytest.raises(TextRejected) as refused:
        text.clean_caption(" \n ")
    assert refused.value.code == "EMPTY"


def test_hashtags_lose_their_sign_and_their_doubles() -> None:
    assert text.clean_hashtags(["#kopi", "Kopi", "es_kopi", "100persenkopi"]) == [
        "kopi",
        "es_kopi",
        "100persenkopi",
    ]
    assert text.clean_hashtags([]) == []


@pytest.mark.parametrize("tag", ["", "#", "dua kata", "kopi!", "ko#pi", "2026", "a" * 51, "kopi" + ZWSP])
def test_a_hashtag_is_one_word(tag: str) -> None:
    with pytest.raises(TextRejected) as refused:
        text.clean_hashtags([tag])
    assert refused.value.code == "HASHTAG_INVALID"


def test_there_are_at_most_ten_hashtags() -> None:
    assert len(text.clean_hashtags([f"kopi{n}" for n in range(10)])) == 10
    with pytest.raises(TextRejected) as refused:
        text.clean_hashtags([f"kopi{n}" for n in range(11)])
    assert refused.value.code == "TOO_MANY"


def test_the_whole_text_has_room_for_2200_characters() -> None:
    """Counted as the platforms do, where an emoji is two."""
    assert text.post_text("Es kopi", ["kopi", "pagi"]) == "Es kopi\n\n#kopi #pagi"
    assert text.post_text("Es kopi", []) == "Es kopi"
    text.check_length("a" * 2200, [])
    text.check_length("\U0001f44d" * 1100, [])
    for caption, tags in (("a" * 2201, []), ("\U0001f44d" * 1101, []), ("a" * 2195, ["kopi"])):
        with pytest.raises(TextRejected) as refused:
            text.check_length(caption, tags)
        assert refused.value.code == "TOO_LONG"


# ---------------------------------------------------------------------- addresses
@pytest.mark.parametrize(
    ("platform", "address"),
    [
        (SocialPlatform.TIKTOK, "https://www.tiktok.com/@kopibukatutup/video/7412345678901234567"),
        (SocialPlatform.TIKTOK, "https://vt.tiktok.com/ZSabc123/"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/reel/1234567890"),
        (SocialPlatform.FACEBOOK, "https://fb.watch/abc123/"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/watch/?v=123"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/kopibukatutup/videos/1234567890/"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/kopibukatutup/posts/pfbid0abc"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/share/r/1AbCdEf/"),
        (SocialPlatform.FACEBOOK, "https://m.facebook.com/story.php?story_fbid=1&id=2"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/photo/?fbid=123&set=a.1"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/permalink.php?story_fbid=1&id=2"),
        (SocialPlatform.TIKTOK, "https://www.tiktok.com/@kopibukatutup/photo/7412345678901234567"),
        (SocialPlatform.TIKTOK, "https://www.tiktok.com/t/ZSabc123/"),
        (SocialPlatform.INSTAGRAM, "https://www.instagram.com/p/DAbc123_x-/"),
        (SocialPlatform.INSTAGRAM, "https://www.instagram.com/reels/DAbc123/"),
        (SocialPlatform.INSTAGRAM, "https://instagram.com/reel/DAbc123/?igsh=abc"),
        (SocialPlatform.INSTAGRAM, "https://www.instagram.com/kopibukatutup/p/DAbc123/"),
    ],
)
def test_an_address_of_the_platform_is_accepted(platform: SocialPlatform, address: str) -> None:
    assert clean_post_url(platform, f"  {address} ") == address


def test_an_address_begins_in_small_letters() -> None:
    """A telephone writes the first letter as a capital; the path keeps its letters."""
    found = clean_post_url(SocialPlatform.TIKTOK, "Https://WWW.TikTok.com/@Kopi/video/1?Lang=id")
    assert found == "https://www.tiktok.com/@Kopi/video/1?Lang=id"


@pytest.mark.parametrize(
    ("platform", "address"),
    [
        (SocialPlatform.TIKTOK, "https://www.tiktok.com/tiktokstudio/upload"),
        (SocialPlatform.TIKTOK, "https://www.tiktok.com/upload?lang=id"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/reels/create"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/reels/create/?surface=PROFILE"),
        (SocialPlatform.INSTAGRAM, "https://www.instagram.com/create/select/"),
        # The page of the account itself: what a person copies when they do not open their post.
        (SocialPlatform.INSTAGRAM, "https://www.instagram.com/kopibukatutup/"),
        (SocialPlatform.INSTAGRAM, "https://www.instagram.com/kopibukatutup?igsh=abc"),
        (SocialPlatform.INSTAGRAM, "https://www.instagram.com/kopibukatutup/reels/"),
        (SocialPlatform.TIKTOK, "https://www.tiktok.com/@kopibukatutup"),
        (SocialPlatform.TIKTOK, "https://www.tiktok.com/@kopibukatutup?lang=id-ID"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/kopibukatutup"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/kopibukatutup/?locale=id_ID"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/kopibukatutup/reels/"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/profile.php?id=100012345"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/people/Kopi-Buka-Tutup/100012345/"),
        (SocialPlatform.FACEBOOK, "https://www.facebook.com/watch/"),
    ],
)
def test_the_page_to_upload_or_of_the_account_is_not_a_post(platform: SocialPlatform, address: str) -> None:
    with pytest.raises(TextRejected) as refused:
        clean_post_url(platform, address)
    assert refused.value.code == "POST_URL_INVALID"


@pytest.mark.parametrize(
    "address",
    [
        "http://www.tiktok.com/@kopi/video/1",
        "https://www.facebook.com/reel/1",  # another platform
        "https://www.tiktok.com.jahat.example/@kopi/video/1",
        "https://jahat.example/https://www.tiktok.com/",
        "https://orang:sandi@www.tiktok.com/@kopi/video/1",
        "https://www.tiktok.com@jahat.example/",
        "https://www.tiktok.com:8443/@kopi/video/1",
        "https://www.tiktok.com/",  # a page, not a post
        "https://www.tiktok.com",
        "https://www.tiktok.com/@kopi/video/1 dan ini",
        "https://www.tiktok.com/\\jahat.example",
        "https://www.tiktok.com/" + "a" * 500,
        "https://www.tiktok.com/" + ZWSP + "a",
        "https://[::1/",
        "javascript:alert(1)",
        "",
    ],
)
def test_any_other_address_is_refused(address: str) -> None:
    with pytest.raises(TextRejected) as refused:
        clean_post_url(SocialPlatform.TIKTOK, address)
    assert refused.value.code == "POST_URL_INVALID"


def test_every_platform_has_its_hosts() -> None:
    assert set(PLATFORMS) == set(SocialPlatform)
    hosts = [rules.hosts for rules in PLATFORMS.values()]
    assert all(hosts)
    assert not frozenset.intersection(*hosts)


# ---------------------------------------------------------------------- moves and what an approval covers
def test_a_publication_moves_only_forward() -> None:
    status = PublicationStatus
    allowed = {
        (status.WAITING, status.APPROVED),
        (status.WAITING, status.DECLINED),
        (status.WAITING, status.WITHDRAWN),
        (status.APPROVED, status.WITHDRAWN),
        (status.APPROVED, status.PUBLISHED),
        (status.PUBLISHED, status.PUBLISHED),  # its address is corrected
        (status.PUBLISHED, status.REMOVED),
    }
    assert {
        (old, new) for old, new in itertools.product(status, status) if new in PUBLICATION_MOVES[old]
    } == allowed
    for old, new in itertools.product(status, status):
        if (old, new) in allowed:
            require_move(old, new, corrected=old is new)
        for corrected in {True, False} - ({old is new} if (old, new) in allowed else set()):
            with pytest.raises(Conflict) as refused:
                require_move(old, new, corrected=corrected)
            assert refused.value.code == "INVALID_PUBLICATION_TRANSITION"


PAYLOAD = Payload(
    publication_id=uuid.UUID(int=1),
    platform=SocialPlatform.TIKTOK,
    account_name="@kopibukatutup",
    caption="Es kopi susu",
    hashtags=("kopi", "pagi"),
    visibility=Visibility.PUBLIC,
    ai_label=True,
    asset_version_id=uuid.UUID(int=2),
    file_sha256="a" * 64,
)


@pytest.mark.parametrize(
    "change",
    [
        {"publication_id": uuid.UUID(int=9)},
        {"platform": SocialPlatform.FACEBOOK},
        {"account_name": "@lain"},
        {"caption": "Es kopi susu!"},
        {"hashtags": ("pagi", "kopi")},
        {"hashtags": ("kopi pagi",)},
        {"visibility": Visibility.PRIVATE},
        {"ai_label": False},
        {"asset_version_id": uuid.UUID(int=9)},
        {"file_sha256": "b" * 64},
    ],
)
def test_an_approval_covers_everything_that_was_asked(change: dict[str, object]) -> None:
    assert len(PAYLOAD.digest()) == 64
    assert replace(PAYLOAD).digest() == PAYLOAD.digest()
    assert replace(PAYLOAD, **change).digest() != PAYLOAD.digest()  # type: ignore[arg-type]


def test_requests_that_wait_since_before_there_were_posts_stay_valid() -> None:
    """The value this very payload had in version 0011: an approval screen may still show one."""
    assert PAYLOAD.digest() == "0d9673ca324d4efd58f964c1b3dd5b9e784c20f9c822a7d0498ccbbddd679c4b"


PHOTOS = tuple(FileHash(uuid.UUID(int=n), "a" * 64, f"{n}" * 64) for n in (2, 3))
OF_POST = replace(
    PAYLOAD, post=PostPayload(uuid.UUID(int=5), files=PHOTOS, prices=(("KOPI_SUSU", Decimal(18000)),))
)


@pytest.mark.parametrize(
    "change",
    [
        {"social_post_id": uuid.UUID(int=9)},
        {"files": PHOTOS[::-1]},
        {"files": PHOTOS[:1]},
        {"files": (PHOTOS[0], replace(PHOTOS[1], copy_sha256="9" * 64))},
        {"files": (PHOTOS[0], replace(PHOTOS[1], file_sha256="9" * 64))},
        {"prices": ()},
        {"prices": (("KOPI_SUSU", Decimal(19000)),)},
    ],
)
def test_the_approval_of_a_post_covers_its_photos_in_order_and_its_prices(change: dict[str, object]) -> None:
    assert OF_POST.post is not None
    assert OF_POST.digest() != PAYLOAD.digest()
    assert replace(OF_POST, post=replace(OF_POST.post, **change)).digest() != OF_POST.digest()  # type: ignore[arg-type]


# ---------------------------------------------------------------------- prices in a text
def test_a_price_is_written_as_the_code_of_its_product() -> None:
    caption = "Kopi susu {{harga:KOPI_SUSU}}, botol {{harga:BOTOL_1L}}. Ya, {{harga:KOPI_SUSU}} saja!"
    assert price_codes(caption) == ["KOPI_SUSU", "BOTOL_1L"]
    assert with_prices(caption, {"KOPI_SUSU": Decimal("18000.00"), "BOTOL_1L": Decimal(95000)}) == (
        "Kopi susu Rp 18.000, botol Rp 95.000. Ya, Rp 18.000 saja!"
    )
    assert price_codes("Harga {hemat} mulai Rp 18.000 (harga: tetap)") == []


@pytest.mark.parametrize(
    "caption",
    [
        "{{harga:kopi_susu}}",
        "{{harga: KOPI_SUSU}}",
        "{{harga:KOPI_SUSU}",
        "{{stok:KOPI_SUSU}}",
        "{{harga}}",
        "harga:KOPI_SUSU}}",
        "{{{harga:KOPI_SUSU}}}",
        "{{harga:{{harga:KOPI_SUSU}}}}",
        "{harga:KOPI_SUSU}",
        "{ Harga : KOPI_SUSU",
        "harga:KOPI_SUSU }",
        "\uff5b\uff5bharga:KOPI_SUSU\uff5d\uff5d",
        # Filled in these would read "Rp 18.000rb" and "Rp Rp 18.000".
        "{{harga:KOPI_SUSU}}rb",
        "{{harga:KOPI_SUSU}}000",
        "Rp {{harga:KOPI_SUSU}}",
        "rp{{harga:KOPI_SUSU}}",
        "Rp. {{harga:KOPI_SUSU}}",
    ],
)
def test_anything_else_in_double_braces_is_named_before_it_goes_online(caption: str) -> None:
    with pytest.raises(TextRejected) as refused:
        price_codes(caption)
    assert refused.value.code == "PLACEHOLDER_INVALID"


# ---------------------------------------------------------------------- what may be published
GOOD = PublishFacts(
    right_kind=True,
    has_file=True,
    has_copy=True,
    archived=False,
    bound=False,
    rights_confirmed=True,
    needs_approval=False,
    approved=False,
    simulated=False,
    inputs=(),
)
FINE = InputFacts(rights_confirmed=True, simulated=False, bound=False)


def test_a_clean_video_with_confirmed_rights_may_be_published() -> None:
    assert publish_blocks(GOOD) == []
    assert publish_blocks(replace(GOOD, inputs=(FINE, FINE))) == []
    assert publish_blocks(replace(GOOD, needs_approval=True, approved=True, inputs=(FINE,))) == []


@pytest.mark.parametrize(
    ("change", "block"),
    [
        ({"right_kind": False}, PublishBlock.NOT_A_VIDEO),
        ({"has_file": False}, PublishBlock.FILE_NOT_READY),
        ({"has_copy": False}, PublishBlock.COPY_NOT_READY),
        ({"archived": True}, PublishBlock.ASSET_ARCHIVED),
        ({"bound": True}, PublishBlock.BOUND_TO_PROJECT),
        ({"rights_confirmed": False}, PublishBlock.RIGHTS_NOT_CONFIRMED),
        ({"simulated": True}, PublishBlock.SIMULATED_ONLY),
        ({"inputs": (FINE, None)}, PublishBlock.INPUT_RIGHTS_NOT_CONFIRMED),
        ({"inputs": (replace(FINE, rights_confirmed=False),)}, PublishBlock.INPUT_RIGHTS_NOT_CONFIRMED),
        ({"inputs": (replace(FINE, simulated=True),)}, PublishBlock.SIMULATED_ONLY),
        ({"inputs": (FINE, replace(FINE, bound=True))}, PublishBlock.BOUND_TO_PROJECT),
        ({"needs_approval": True, "inputs": (FINE,)}, PublishBlock.VERSION_NOT_APPROVED),
        # A render that names no material cannot be judged.
        ({"needs_approval": True, "approved": True}, PublishBlock.INPUT_RIGHTS_NOT_CONFIRMED),
    ],
)
def test_one_thing_wrong_is_one_reason(change: dict[str, object], block: PublishBlock) -> None:
    assert publish_blocks(replace(GOOD, **change)) == [block]  # type: ignore[arg-type]
