"""Page for choosing the AI model."""
from html import escape

import streamlit as st

from agent import ai, settings
from screens.common import card_head, icon, page_head

CHOICES = {
    "local": ("The free AI on this computer", "Messages never leave this computer. It costs nothing and needs a good graphics card."),
    "claude": ("Claude, from Anthropic", "Bigger and faster. Messages are sent to Anthropic, and every scan and every question costs money."),
}


def line(good, words, then=""):
    sign, look = ("check_circle", "good") if good else ("error", "late")
    st.html(f'<p class="check {look}">{icon(sign)}<span><b>{escape(words)}</b>' + f"<small>{escape(then)}</small>" * bool(then) + "</span></p>")


def local():
    """Show the status of the local model."""
    card_head("Is it ready?", "The app Ollama runs the AI on this computer.")
    there = ai.local_models()
    if there is None:
        line(False, "Ollama is not running", "Open the Ollama app. If you do not have it yet, get it from ollama.com.")
    else:
        line(True, "Ollama is running")
        for model, does in [(settings.LOCAL_MODEL, "It reads messages and writes answers."),
                            (settings.SEARCH_MODEL, "It finds texts with the same meaning.")]:
            line(model in there, model + (" is there" if model in there else " is missing"), does)
            if model not in there:
                st.code(f"ollama pull {model}", language="powershell")
    st.button("Check again", icon=":material/refresh:")


def claude():
    card_head("Before you use it")
    st.html('<ul class="effects"><li>You need an Anthropic account that allows 30-day data retention. Sign in once in a terminal:</li></ul>')
    st.code("ant auth login", language="powershell")
    st.html('<ul class="effects"><li>Or set ANTHROPIC_API_KEY to a key from the Claude Console.</li>'
            "<li>Email addresses, card numbers and bank account numbers are taken out before a message is sent.</li>"
            "<li>This option was tested against a stand-in, not yet against the real service.</li>"
            "<li>The next time you open the app, it starts with the free AI again.</li></ul>")


page_head("AI model", "One choice for the whole app: for scans, questions and tests.")
left, right = st.columns([1.15, 1], gap="small")
with left, st.container(border=True, key="card-choice"), st.container(key="list-ai"):
    card_head("Which AI should work for you?")
    options = list(CHOICES)
    st.session_state.ai = st.radio(
        "Which AI should work for you?", options, options.index(st.session_state.get("ai", "local")), label_visibility="collapsed",
        format_func=lambda name: CHOICES[name][0], captions=[about for _, about in CHOICES.values()], width="stretch", key="pick-ai")
with right, st.container(border=True, key="card-ready"):
    if st.session_state.ai == "local":
        local()
    else:
        claude()
