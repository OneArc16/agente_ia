import pytest

from app.telefonos import enmascarar, hash_telefono, normalizar_movil_co


@pytest.mark.parametrize(
    "entrada", ["3001234567", "+57 300 123 4567", "573001234567", "(300) 123-4567"]
)
def test_valid_colombian_mobiles_normalize_to_e164(entrada):
    assert normalizar_movil_co(entrada) == "+573001234567"


@pytest.mark.parametrize(
    "entrada",
    ["12345", "", "abc", "6015551234", "+1 202 555 0143", "30012345678901"],
    ids=["short", "empty", "text", "landline-bogota", "us-number", "too-long"],
)
def test_invalid_or_non_mobile_numbers_are_rejected(entrada):
    assert normalizar_movil_co(entrada) is None


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("+573001234567", "+57******4567"),
        ("3001234567", "******4567"),
        ("123", "****"),
        (None, "<sin-telefono>"),
    ],
)
def test_mask_keeps_only_last_four_digits(entrada, esperado):
    assert enmascarar(entrada) == esperado


def test_hash_is_keyed_and_stable():
    a = hash_telefono("+573001234567", b"clave-1")
    assert a == hash_telefono("+573001234567", b"clave-1")
    assert a != hash_telefono("+573001234567", b"clave-2")
    assert "3001234567" not in a
