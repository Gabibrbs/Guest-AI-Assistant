"""Building the prompt and reading the model's answer (sources and "not in the documents")."""

import pytest

from assistant.prompt import Answer, build_prompt, parse_answer

DOCUMENTS = {
    "the-house.md": "Wi-Fi password: azulejo2026",
    "house-rules.md": "Quiet hours from 22:00 to 08:00.",
}
NAMES = list(DOCUMENTS)


# ---------- build_prompt ----------

def test_prompt_has_every_document_delimited_with_its_name():
    prompt = build_prompt(DOCUMENTS, "What is the Wi-Fi password?", "Casa Test")

    for name, text in DOCUMENTS.items():
        assert f'<document name="{name}">\n{text}\n</document>' in prompt


def test_prompt_has_question_business_name_and_rules():
    prompt = build_prompt(DOCUMENTS, "  Há berço?  ", "Casa Test")

    assert "Question: Há berço?\nAnswer:" in prompt  # question without the extra spaces, at the end
    assert "Casa Test" in prompt
    assert "SOURCE: none" in prompt                   # the "not in the documents" rule
    assert "same language as the question" in prompt


def test_prompt_says_to_answer_in_the_questions_language_not_the_examples():
    prompt = build_prompt(DOCUMENTS, "And the address?", "Casa Test")

    assert ("ALWAYS answer in the language of the guest's current question, "
            "never in the language of the examples below.") in prompt
    # two "not in the guide" examples in different languages, so neither language is copied
    assert "Answer: Essa informação não consta do guia da casa." in prompt
    assert "Answer: That information is not in the house guide." in prompt


def test_prompt_says_not_to_assume_the_hosts_gender():
    prompt = build_prompt(DOCUMENTS, "Question?", "Casa Test")

    assert "Do not assume the host's gender, not even from their name." in prompt
    assert '"the host", translated into the guest\'s language' in prompt


def test_real_documents_come_after_the_examples():
    prompt = build_prompt(DOCUMENTS, "Question?", "Casa Test")
    assert prompt.index("example-guide.md") < prompt.index("the-house.md")


def test_braces_in_documents_or_question_do_not_break_the_prompt():
    prompt = build_prompt({"code.txt": "Door code {1234}"}, "What is {this}?", "Casa Test")
    assert "Door code {1234}" in prompt
    assert "What is {this}?" in prompt


# ---------- Conversation history (follow-up questions) ----------

def turns(*numbers):
    """A conversation with one exchange per number: "Question 1?" -> "Answer 1."."""
    return [{"question": f"Question {n}?", "answer": Answer(text=f"Answer {n}.", sources=["the-house.md"])}
            for n in numbers]


def test_empty_conversation_gives_the_same_prompt_as_no_history():
    without = build_prompt(DOCUMENTS, "Question?", "Casa Test")

    assert build_prompt(DOCUMENTS, "Question?", "Casa Test", history=[]) == without
    assert "<history>" not in without


def test_history_has_only_the_last_3_exchanges_oldest_first():
    prompt = build_prompt(DOCUMENTS, "And check-out?", "Casa Test", history=turns(1, 2, 3, 4, 5))

    assert "Question 1?" not in prompt and "Answer 2." not in prompt
    block = prompt[prompt.index("<history>\n"):prompt.index("</history>")]
    assert block == ("<history>\n"
                     "Guest: Question 3?\nAssistant: Answer 3.\n"
                     "Guest: Question 4?\nAssistant: Answer 4.\n"
                     "Guest: Question 5?\nAssistant: Answer 5.\n")


def test_history_comes_after_the_documents_and_before_the_current_question():
    prompt = build_prompt(DOCUMENTS, "And check-out?", "Casa Test", history=turns(1))

    assert prompt.index("house-rules.md") < prompt.index("<history>\n")
    assert prompt.index("</history>") < prompt.index("Question: And check-out?\nAnswer:")
    assert prompt.endswith("Question: And check-out?\nAnswer:")


def test_history_rules_keep_the_answer_in_the_documents_and_the_current_language():
    prompt = build_prompt(DOCUMENTS, "And the address?", "Casa Test", history=turns(1))

    assert "Use it ONLY to understand what the current question refers to" in prompt
    assert "Take the answer ONLY from the documents above. Never take it from an earlier answer" in prompt
    assert "ALWAYS answer in the language of the current question" in prompt


def test_braces_in_the_history_do_not_break_the_prompt():
    history = [{"question": "Code {x}?", "answer": Answer(text="It is {1234}.")}]
    prompt = build_prompt(DOCUMENTS, "Question?", "Casa Test", history=history)
    assert "Guest: Code {x}?\nAssistant: It is {1234}." in prompt


# ---------- parse_answer ----------

def test_answer_with_one_source():
    answer = parse_answer("The password is azulejo2026.\nSOURCE: the-house.md", NAMES)

    assert answer.text == "The password is azulejo2026."
    assert answer.sources == ["the-house.md"]
    assert answer.found is True


def test_answer_with_several_sources():
    answer = parse_answer("Text.\nSOURCE: the-house.md, house-rules.md", NAMES)
    assert answer.sources == ["the-house.md", "house-rules.md"]


@pytest.mark.parametrize("source_line", ["SOURCE: none", "SOURCE: None", "source: none", "  SOURCE:none  "])
def test_answer_not_in_the_documents(source_line):
    answer = parse_answer(f"Essa informação não consta do guia da casa.\n{source_line}", NAMES)

    assert answer.found is False
    assert answer.sources == []
    assert answer.text == "Essa informação não consta do guia da casa."


def test_made_up_source_names_are_dropped():
    answer = parse_answer("Text.\nSOURCE: the-house.md, secret-file.md", NAMES)
    assert answer.sources == ["the-house.md"]


def test_repeated_and_quoted_sources_are_cleaned():
    answer = parse_answer('Text.\nSOURCE: "the-house.md", the-house.md', NAMES)
    assert answer.sources == ["the-house.md"]


def test_answer_without_source_line():
    answer = parse_answer("The password is azulejo2026.", NAMES)

    assert answer.text == "The password is azulejo2026."
    assert answer.sources == []
    assert answer.found is True


def test_multi_line_answer_keeps_its_lines():
    raw = "Check-out is at 11:00.\nBags can stay until 15:00.\n\nSOURCE: the-house.md\n"
    answer = parse_answer(raw, NAMES)
    assert answer.text == "Check-out is at 11:00.\nBags can stay until 15:00."
