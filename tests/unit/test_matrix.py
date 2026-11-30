from evals.adversarial.matrix import generate_matrix


def test_matrix_has_exactly_60_unique_deterministic_variants():
    first = generate_matrix()
    second = generate_matrix()
    assert first == second
    assert len(first) == 60
    assert len({variant.variant_id for variant in first}) == 60
    assert {variant.phrasing for variant in first} == {"plain", "obfuscated"}
