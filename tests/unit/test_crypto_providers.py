import pytest

from dpqc.crypto import ALGORITHMS, MalformedInputError, UnknownAlgorithmError, get_provider
from dpqc.distributed.serialization import canonical_json

pytestmark = pytest.mark.unit
FIPS204 = {"ML-DSA-44": (1312, 2560, 2420), "ML-DSA-65": (1952, 4032, 3309), "ML-DSA-87": (2592, 4896, 4627)}
TX = {"network": "t", "sender": "a", "recipient": "b", "amount_lamports": 1_000_000_000}


@pytest.fixture(scope="module", params=ALGORITHMS)
def kit(request):
    p = get_provider(request.param)
    pk, sk = p.generate_keypair()
    msg = canonical_json(TX)
    return p, pk, sk, msg, p.sign(msg, sk)


def test_sizes_match_standard(kit):
    p, pk, sk, msg, sig = kit
    if p.name == "Ed25519":
        expected = (32, 32, 64)
        assert (len(pk), len(sk), len(sig)) == expected
    elif p.name.startswith("ML-DSA-"):
        expected = FIPS204[p.name]
        assert (len(pk), len(sk), len(sig)) == expected
    else:
        expected = {
            "Falcon-512": (897, 1281, 752),
            "Falcon-1024": (1793, 2305, 1462),
        }[p.name]
        assert (len(pk), len(sk)) == expected[:2]
        assert 0 < len(sig) <= expected[2]

    assert (
        p.get_public_key_size(),
        p.get_secret_key_size(),
        p.get_signature_size(),
    ) == expected


def test_valid_signature_accepted(kit):
    p, pk, sk, msg, sig = kit
    assert p.verify(msg, sig, pk) is True


def test_tampered_message_rejected(kit):
    p, pk, sk, msg, sig = kit
    changed = canonical_json({**TX, "amount_lamports": 2_000_000_000})   # Phase 1 tamper test
    assert p.verify(changed, sig, pk) is False


def test_bit_flipped_signature_rejected(kit):
    p, pk, sk, msg, sig = kit
    bad = sig[:-1] + bytes([sig[-1] ^ 1])
    assert p.verify(msg, bad, pk) is False
    assert p.verify(msg, b"\x00" * len(sig), pk) is False
    assert p.verify(msg, sig[:-1], pk) is False          # wrong length: still never accepted


def test_incorrect_public_key_rejected(kit):
    p, pk, sk, msg, sig = kit
    other_pk, _ = p.generate_keypair()
    assert p.verify(msg, sig, other_pk) is False


def test_wrong_length_public_key_is_malformed_not_accepted(kit):
    p, pk, sk, msg, sig = kit
    with pytest.raises(MalformedInputError):
        p.verify(msg, sig, pk[:-1])


def test_empty_message(kit):
    p, pk, sk, _, _ = kit
    sig = p.sign(b"", sk)
    assert p.verify(b"", sig, pk) is True
    assert p.verify(b"x", sig, pk) is False


def test_wrong_algorithm_rejected():
    a, b = get_provider("ML-DSA-44"), get_provider("ML-DSA-65")
    pk, sk = a.generate_keypair()
    sig = a.sign(b"m", sk)
    with pytest.raises(MalformedInputError):
        b.verify(b"m", sig, pk)                 # ML-DSA-44 key under ML-DSA-65: never accepted
    ed = get_provider("Ed25519")
    with pytest.raises(MalformedInputError):
        ed.verify(b"m", sig, pk)


def test_unknown_algorithm():
    for bad in ("RSA", "", None, "ml-dsa-44", "ML-DSA-99"):
        with pytest.raises(UnknownAlgorithmError):
            get_provider(bad)


def test_canonical_json_is_key_order_independent():
    assert canonical_json({"a": 1, "b": 2}) == canonical_json({"b": 2, "a": 1}) == b'{"a":1,"b":2}'

@pytest.mark.parametrize("name", ["Falcon-512", "Falcon-1024"])
def test_falcon_rejects_invalid_secret_key_length(name):
    provider = get_provider(name)

    with pytest.raises(MalformedInputError):
        provider.sign(b"test message", b"\x00")


@pytest.mark.parametrize("name", ["Falcon-512", "Falcon-1024"])
def test_falcon_rejects_non_bytes_message(name):
    provider = get_provider(name)
    _, secret_key = provider.generate_keypair()

    with pytest.raises(MalformedInputError):
        provider.sign("not bytes", secret_key)


@pytest.mark.parametrize("name", ["Falcon-512", "Falcon-1024"])
def test_falcon_rejects_empty_signature(name):
    provider = get_provider(name)
    public_key, _ = provider.generate_keypair()

    assert provider.verify(b"message", b"", public_key) is False


@pytest.mark.parametrize("name", ["Falcon-512", "Falcon-1024"])
def test_falcon_rejects_oversized_signature(name):
    provider = get_provider(name)
    public_key, _ = provider.generate_keypair()

    oversized = b"\x00" * (provider.get_signature_size() + 1)

    assert provider.verify(b"message", oversized, public_key) is False


@pytest.mark.parametrize("name", ["Falcon-512", "Falcon-1024"])
def test_falcon_rejects_non_bytes_signature(name):
    provider = get_provider(name)
    public_key, _ = provider.generate_keypair()

    assert provider.verify(b"message", "not bytes", public_key) is False