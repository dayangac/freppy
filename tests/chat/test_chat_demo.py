from types import SimpleNamespace

from chat_helpers import said, step

from freppy.chat.demo import reply


async def test_the_scripted_chat_checks_and_explains(desk):
    d = desk()
    d.model._fn = reply
    chat = await d.say("check it")
    assert "1 error and 0 warnings" in said(chat)[-1]
    chat = await d.say("what is R1", chat)
    assert "10k" in said(chat)[-1]
    chat = await d.say("which?", chat)
    assert (chat.status, chat.items[-1].options[0]) == ("waiting", "Check it")


def test_every_scripted_reply_fits_the_form():
    call = SimpleNamespace(label="chat.step", prompt='The user\'s latest message, as JSON: ["hm"]')
    assert reply(call).keys() == step().keys()
