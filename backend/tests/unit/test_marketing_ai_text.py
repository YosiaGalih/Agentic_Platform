"""What an AI may write into a post (docs/phase-8/DESIGN.md section 6), and what a person is asked to read."""

from __future__ import annotations

import pytest
from app.domains.marketing.ai_text import figures_in, says_a_figure
from app.domains.publishing.claims import Claim, claims_in

NAMES = ("Kopi Susu Gula Aren", "Kopi Botol 1L", "Es Kopi 9", "Dua Rasa", "77")


@pytest.mark.parametrize(
    "text",
    [
        "Hujan sore begini enaknya Kopi Susu Gula Aren hangat.",
        "Kopi Botol 1L siap di kulkas.",
        "KOPI BOTOL 1L untuk di rumah",
        "Cobain Dua Rasa, ya.",
        "Secangkir hangat untuk hari ini \u2615",
        "Salah satu kesukaan tamu kami",
        "Mampir, harganya {{harga:KOPI_SUSU}}.",
        "#KopiBotol1L",
        "Es Kopi 9 untuk siang yang terik",
        # Nothing counted: an empty stomach, an empty table, words that only hold a number's letters.
        "Perut kosong? Mampir dulu.",
        "Meja kosong di pojok menunggumu.",
        "Tim kesebelasan kampung bersatu lagi di sini.",
        "Pempek dan es kopi, kedua sahabat sore.",
    ],
)
def test_words_names_and_prices_from_the_list_are_fine(text: str) -> None:
    assert says_a_figure(text, NAMES) is False


@pytest.mark.parametrize(
    "text",
    [
        "Cuma 18000!",
        "Kopi Botol 1L hanya 25 ribu",
        "Kopi Botol 11L",  # not that name
        "Diskon separuh harga",
        "beli satu dapat dua",
        "Hemat lima puluh persen",
        "Hemat %",
        "Rp mulai dari sekian",
        "Buka jam \u2466",  # a circled seven
        "Setengah harga sampai malam",
        "77 tamu pertama",  # a name of figures alone hides nothing
        "Kopi {{harga:KOPI_SUSU}} jadi 12.000",
        # Spelled together, as in a hashtag.
        "#DiskonLimaPuluhPersen",
        "#CumaLimaRibu",
        "#diskonlimapuluhpersen",
        "#DISKONSEPULUHPERSEN",
        "#promo_dua_gratis_satu",
        "hanya duapuluhribu",
        "cuma sepuluhribu",
        "Diskon \uff05",  # full width
        "Diskon \u066a",  # Arabic
        # English and what people say.
        "Buy one get one",
        "Half price sampai malam",
        "separo harga",
        "seperlima harga",
        "Cuma goceng!",
        "mulai serebu",
        "\uff11\uff18 ribu",
    ],
)
def test_a_figure_of_its_own_is_found(text: str) -> None:
    assert says_a_figure(text, NAMES) is True


def test_every_field_that_says_a_figure_is_named() -> None:
    fields = {"title": "Kopi pagi", "caption": "Diskon 10%", "hashtags": ["Kopi", "Promo99"], "picture": None}
    assert figures_in(fields, NAMES) == ["caption", "hashtags"]


@pytest.mark.parametrize(
    ("text", "kind", "words"),
    [
        ("Kopi ini menyehatkan jantung.", Claim.HEALTH, "menyehatkan"),
        ("Bagus untuk DIET kamu", Claim.HEALTH, "diet"),
        ("bebas gula, tetap manis", Claim.HEALTH, "bebas gula"),
        ("Kopi terbaik di kota", Claim.SUPERLATIVE, "terbaik"),
        ("nomor satu di Bandung", Claim.SUPERLATIVE, "nomor satu"),
        ("Rasa paling enak", Claim.SUPERLATIVE, "paling enak"),
        ("Sudah halal dan BPOM", Claim.CERTIFIED, "halal"),
        ("Beli sekarang, GRATIS roti", Claim.OFFER, "gratis"),
        ("diskon buat kamu", Claim.OFFER, "diskon"),
        ("Buy one get one untuk semua", Claim.OFFER, "buy one get one"),
        ("Free ongkir", Claim.OFFER, "free"),
        ("Pakai voucher ini", Claim.OFFER, "voucher"),
        ("Tukar kuponmu", Claim.OFFER, "kuponmu"),
    ],
)
def test_what_a_person_should_check_is_marked_with_its_words(text: str, kind: Claim, words: str) -> None:
    found = claims_in(text)
    assert [claim.kind for claim in found] == [kind]
    assert found[0].words[0] == words


def test_ordinary_text_is_not_marked() -> None:
    assert claims_in("Hujan sore, kopi susu hangat, dan cerita kita. Dietmar suka obatik.") == []


def test_a_claim_is_found_however_it_is_dressed_and_said_once() -> None:
    fancy = (
        "\U0001d413\U0001d404\U0001d411\U0001d401\U0001d400\U0001d408\U0001d40a dan terbaik, sungguh TERBAIK"
    )
    assert [(claim.kind, claim.words) for claim in claims_in(fancy)] == [(Claim.SUPERLATIVE, ("terbaik",))]


def test_hashtags_are_read_word_by_word_too() -> None:
    assert [claim.words for claim in claims_in("Selamat pagi\n\n#KopiTerbaik #promo_gratis")] == [
        ("terbaik",),
        ("promo", "gratis"),
    ]
