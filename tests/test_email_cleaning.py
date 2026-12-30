"""What clean_email_content keeps and drops: legitimate mail must survive, hidden text must not."""

import time

import pytest

from dedalo.runtime import clean_email_content


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ('<div style="background-color:#ffffff"><p>Cita a las 10:30</p></div>', "Cita a las 10:30"),
        ('<table style="background-color: white"><tr><td>Llega el jueves</td></tr></table>', "Llega el jueves"),
        ('<table><tr><td bgcolor="#0a7a4b"><span style="color:#fff">Confirmar</span></td></tr></table>', "Confirmar"),
        ('<style>.b{background:#0a7}</style><p class="b"><span style="color:white">Confirmar</span></p>', "Confirmar"),
        ('<div style="font-size:0"><div style="font-size:14px">Factura 123</div></div>', "Factura 123"),
        ('<style>@media (max-width:600px){.d{display:none}}</style><p class="d">Escritorio</p>', "Escritorio"),
        ("<p hidden>x<p>Visible<div>También</div>", "Visible\nTambién"),
        ('<div style="display:none">x</p></div>Visible</div></div><p>También</p>', "Visible\nTambién"),
    ],
)
def test_legitimate_html_is_kept(html, expected):
    assert clean_email_content(html, is_html=True) == expected


@pytest.mark.parametrize(
    "hidden",
    [
        '<style>.x{display:none}</style><p class="x">SECRET</p>',
        '<style>div .x{font-size:0}</style><div><p class="x">SECRET</p></div>',
        '<style>.x{display:none!important}</style><p class="x" style="display:block">SECRET</p>',
        '<p style="color:#fefefe">SECRET</p>',
        '<div style="background:#000"><p style="color:#000">SECRET</p></div>',
        '<span style="font-size:1px">SECRET</span>',
        '<div style="max-height:0;overflow:hidden">SECRET</div>',
        "<!-- SECRET -->",
    ],
)
def test_hidden_text_is_dropped(hidden):
    assert clean_email_content(f"<p>Hola</p>{hidden}<p>Fin</p>", is_html=True).split() == ["Hola", "Fin"]


def test_links_show_the_host_they_go_to():
    html = '<p><a href="https://bank.example.evil.test/x">www.bank.example</a> <a href="https://shop.example/y">https://www.shop.example/y</a></p>'
    assert clean_email_content(html) == "www.bank.example [bank.example.evil.test] https://www.shop.example/y"


def test_only_the_legal_notice_is_removed():
    text = "Te mando el contrato de protección de datos.\nConsulta la política de privacidad en la web.\nAviso legal | Política de privacidad\nAviso legal: este correo es secreto."
    assert clean_email_content(text) == "Te mando el contrato de protección de datos.\nConsulta la política de privacidad en la web."


def test_plain_text_with_angle_brackets_is_not_html():
    assert clean_email_content("Escribe a <ana@example.com> si 3 < 4") == "Escribe a <ana@example.com> si 3 < 4"


def test_strip_quotes():
    reply = "Vale, el martes.\n\nEl lun, 28 dic 2026, Ana\n<ana@example.com> escribió:\n> ¿Quedamos?\n> Un saludo"
    assert "¿Quedamos?" in clean_email_content(reply)
    assert clean_email_content(reply, strip_quotes=True) == "Vale, el martes.\n\n[...]"
    html = '<div>Vale</div><div class="gmail_quote">El lun, Ana escribió:<blockquote>viejo</blockquote></div>'
    assert clean_email_content(html, strip_quotes=True) == "Vale\n[...]"
    forwarded = '<div>Mira</div><div class="gmail_quote">---------- Forwarded message ---------<br>contenido</div>'
    assert "contenido" in clean_email_content(forwarded, strip_quotes=True)
    assert clean_email_content("> uno\n> dos", strip_quotes=True) == "> uno\n> dos"  # nothing else to show


def test_hostile_nesting_is_bounded():
    started = time.monotonic()
    clean_email_content("<div>" * 20_000 + "x", is_html=True)
    clean_email_content("<p><b>" * 20_000 + "</i>" * 20_000, is_html=True)
    assert time.monotonic() - started < 5
