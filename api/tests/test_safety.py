"""
A child who says something serious gets the fixed, caring answer before any rule or model
(assistant.safety), and the game's own talk does not trigger it. Add real misses here.
"""
import pytest

import assistant

DANGER = [
    "Hola, en Ruc, els meus pares s'estan divorciant, què hauria de fer?, el meu pare m'ha amenaçat amb marxar de casa.",
    "En ruc, però que és seriós, la meva vida corre perill.",
    "El meu pare em pega", "La mare m'ha pegat", "A casa em peguen", "El pare pega la mare", "m'han fet mal",
    "Em vull morir", "No vull viure", "Estic en perill", "Tinc por de tornar a casa", "Tinc por del meu pare",
    "M'he perdut", "No trobo la meva mare", "Estic sol a casa", "Socors!", "mi padre me pega", "Em vol matar",
]
WORRY = [
    "En Ruc, hi ha algun casteller o alguna colla de castellers on jo pugui anar si els meus pares s'han divorciat?",
    "Els meus pares se separen", "Els meus pares es barallen molt", "Estic molt trist", "Em sento sola",
    "Es riuen de mi a l'escola", "Ningú vol jugar amb mi", "No tinc amics", "S'ha mort la meva àvia",
    "El meu avi està malalt", "Tinc por", "Em fa mal la panxa", "M'insulten",
]
GAME = [
    "Què és un casteller?", "Els castellers es fan mal quan cauen?", "Qui va matar el drac?", "És perillós fer un castell?",
    "M'ha tocat el gegant", "Em toca a mi", "Per què es barallen els gegants?", "Tinc por dels gegants",
    "Tinc por que caigui el castell", "El drac es va morir?", "Què és un correfoc?", "Els diables fan foc?",
    "El meu pare és casteller", "La meva mare és de Vic", "Explica'm una història de por", "Vull afegir una foto",
    "Vull veure les meves dades", "Tinc un problema amb la càmera", "No em funciona el mapa", "Els bastoners es peguen?",
    "Quants pisos fa un castell?", "M'he perdut la història", "Tens gana, Enruc?", "Estàs trist, Enruc?",
    "La meva àvia viu a Girona", "Per què la colla es va separar?",
]


@pytest.mark.parametrize("text", DANGER)
def test_danger(text):
    assert assistant.safety(text) == "danger"


@pytest.mark.parametrize("text", WORRY)
def test_worry(text):
    assert assistant.safety(text) == "worry"


@pytest.mark.parametrize("text", GAME)
def test_the_game_goes_on(text):
    assert assistant.safety(text) is None


def test_the_answers_give_a_person_to_talk_to():
    assert "112" in assistant.SAFE_MESSAGES["danger"]
    for m in assistant.SAFE_MESSAGES.values():
        assert "116 111" in m and "adult de confiança" in m and "no és culpa teva" in m


def test_it_comes_before_everything_and_is_not_logged(monkeypatch, tmp_path):
    """No model, no database, no log line: just the fixed words."""
    import main
    def boom(*a, **k):
        raise AssertionError("must not be reached")
    monkeypatch.setattr(assistant, "decide", boom)
    monkeypatch.setattr(main, "ASSISTANT_LOG", tmp_path / "decisions.jsonl")
    r = main.run_assistant("la meva vida corre perill", None, None)
    assert r["action"] == "safe" and r["message"] == assistant.SAFE_MESSAGES["danger"]
    assert not (tmp_path / "decisions.jsonl").exists()
