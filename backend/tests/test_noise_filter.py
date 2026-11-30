"""Deterministic noise filter tests: only unambiguous conversation is filtered."""

from app.ai.noise_filter import is_noise


def test_english_greetings_are_noise():
    assert is_noise("hello")
    assert is_noise("Hi")
    assert is_noise("Good morning everyone!")
    assert is_noise("good evening all")


def test_bangla_greetings_and_acknowledgements_are_noise():
    assert is_noise("আসসালামু আলাইকুম")
    assert is_noise("শুভ সকাল")
    assert is_noise("ধন্যবাদ")
    assert is_noise("ঠিক আছে")
    assert is_noise("কেমন আছেন")


def test_thanks_and_single_words_are_noise():
    assert is_noise("Thanks")
    assert is_noise("thank you")
    assert is_noise("ok")
    assert is_noise("okay")
    assert is_noise("yes")
    assert is_noise("no")
    assert is_noise("k")


def test_symbol_and_emoji_only_are_noise():
    assert is_noise("👍")
    assert is_noise("😊😊")
    assert is_noise("...")
    assert is_noise("   ")


def test_none_and_empty_are_noise():
    assert is_noise(None)
    assert is_noise("")
    assert is_noise("  ")


def test_english_issue_is_not_noise():
    assert not is_noise("The street light near the school is not working")
    assert not is_noise("Printer on the 2nd floor is jammed, paper stuck")


def test_bangla_issue_is_not_noise():
    assert not is_noise("আমাদের এলাকায় ৩ দিন ধরে কারেন্ট নেই")
    assert not is_noise("রাস্তার পাশে অনেক ময়লা জমে আছে")


def test_mixed_update_is_not_noise():
    assert not is_noise("আগের সমস্যাটা এখনও ঠিক হয় নাই। Please check again")
    assert not is_noise("Problem ta ekhono solve hoy nai")