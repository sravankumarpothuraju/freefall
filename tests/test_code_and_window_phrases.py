"""Coding, short dictation and window placement, as said out loud."""

import everyday_phrases as phrases
import pytest

IDE, WEB, NOTES = phrases.IDE, phrases.WEB, phrases.NOTES
key, box = phrases.key, phrases.box
IJ, CHROME = 'open "IntelliJ IDEA Ultimate"', 'open "Google Chrome"'
LEFT, RIGHT = "press control+fn+left", "press control+fn+right"


@pytest.mark.parametrize(("text", "app", "want"), [
    ("Go to class order service.", IDE, box("cmd+o", "OrderService")),
    ("Open the payment controller class.", IDE, box("cmd+o", "PaymentController")),
    ("Find file pom.xml.", IDE, box("cmd+shift+o", "pom.xml")),
    ("Open file application dot yml.", IDE, box("cmd+shift+o", "application.yml")),
    ("Go to method process payment.", IDE, box("cmd+option+o", "processPayment")),
    ("Open class order service.", WEB, None),
    ("Open the next file.", IDE, key("cmd+shift+]")),
    ("Open the test class.", IDE, key("cmd+shift+t")),
    ("Open the file I changed yesterday.", IDE, None),
    ("Find the class that sends the email.", IDE, None),
    ("Delete this line.", IDE, key("cmd+delete")),
    ("Delete this line.", NOTES, None),
    ("Move this line up.", IDE, key("option+shift+up")),
    ("New line.", IDE, key("shift+return")),
    ("Previous error.", IDE, key("shift+f2")),
    ("Run again.", IDE, key("control+r")),
    ("Collapse all.", IDE, key("cmd+shift+-")),
    ("Go to test.", IDE, key("cmd+shift+t")),
    ("Show the changes.", IDE, key("cmd+0")),
    ("Type new order service.", IDE, ['type "new order service"']),
    ("Type if count equals zero.", IDE, ['type "if count equals zero"']),
    ("Type a semicolon.", IDE, ['type ";"']),
    ("Type hello and press enter.", NOTES, ['type "hello"', "press return"]),
    ("Type a reply to Anna.", IDE, None),
    ("Type a unit test for this class.", IDE, None),
    ("Type hello in the search box.", IDE, None),
    ("Type new order service.", NOTES, None),
    ("Type get status and press enter.", IDE, ['type "git status"', "press return"]),
    ("Type get status.", IDE, ['type "get status"']),
    ("Type mvn test and hit return.", phrases.TERM, ['type "mvn test"', "press return"]),
    ("Write out invalid request.", IDE, ['type "invalid request"']),
    ("Write release notes.", IDE, None),
    ("Type hello but do not press enter.", NOTES, None),
    ("Type hello in Slack and press enter.", IDE, None),
    ("Type hello in Notes.", IDE, None),
    ("Can I delete this line?", IDE, None),
    ("Type hello when I press enter.", phrases.TERM, None),
    ("Type hello in Slack for me and press enter.", IDE, None),
    ("Can this app run?", IDE, None),
    ("Can we delete this line?", IDE, None),
    ("Delete line one.", IDE, None),
    ("Comment out line one.", IDE, None),
    ("Move this line up one.", IDE, key("option+shift+up")),
    ("I need to type git push and press enter.", phrases.TERM, None),
    ("Type the words goodbye for now.", NOTES, ['type "goodbye for now"']),
    ("Write out release notes.", IDE, None),
    ("Write out what I just said.", NOTES, None),
    ("Show me where this commit is.", IDE, None),
    ("Go to line one twenty three.", IDE, None),
    ("Go to line one two three.", IDE, None),
    ("Go to line one hundred and twenty three.", IDE, ["press cmd+l", "wait 400", 'type "123"', "press return"]),
    ("Type in valid customer id.", IDE, ['type "invalid customer id"']),
    ("Go to the breakpoint.", IDE, None),
    ("Go to the bookmark.", IDE, None),
    ("Write out code to reverse strings.", IDE, None),
    ("Show the class diagram.", IDE, None),
    ("Go back to where I navigated from.", IDE, key("cmd+[")),
    ("Can I undo the last edit?", NOTES, None),
    ("Show the breakpoint.", IDE, None),
    ("Show me the new line.", IDE, None),
    ("Show method signature.", IDE, None),
    ("Open the file containing credentials.", IDE, None),
    ("Show this file's history.", IDE, None),
    ("Write a test.", IDE, None),
    # The same commands in other words
    ("Take me to the definition.", IDE, key("cmd+b")),
    ("Show me where this is declared.", IDE, key("cmd+b")),
    ("Let me rename this.", IDE, key("shift+f6")),
    ("Run it once.", IDE, key("control+r")),
    ("Let me know when the tests pass.", IDE, None),
    ("Let me think about the build.", IDE, None),
    ("Where's this used?", IDE, key("option+f7")),
    ("Jump to the next error.", IDE, key("f2")),
    ("Fire up the app.", IDE, key("control+r")),
    ("Fire up the app.", NOTES, None),
    ("The app is running.", IDE, None),
    ("Is there a next error?", IDE, None),
    ("Do not run the app.", IDE, None),
    ("Look at the commit.", IDE, None),
    ("Move the line.", IDE, None),
    ("Go to line forty-two.", IDE, ["press cmd+l", "wait 400", 'type "42"', "press return"]),
    ("Open application dot properties.", IDE, box("cmd+shift+o", "application.properties")),
    ("Press down three times.", IDE, ["press down"] * 3),
])
def test_code(text, app, want):
    assert phrases.run(text, app) == want


@pytest.mark.parametrize(("text", "want"), [
    ("IntelliJ left, Chrome right.", [IJ, LEFT, CHROME, RIGHT]),
    ("IntelliJ left Chrome right.", [IJ, LEFT, CHROME, RIGHT]),
    ("Side by side IntelliJ and Chrome.", [IJ, LEFT, CHROME, RIGHT]),
    ("Split screen with IntelliJ and Chrome.", [IJ, LEFT, CHROME, RIGHT]),
    ("Snap left.", [LEFT]),
    ("Maximize.", ["press control+fn+f"]),
    ("Top half.", ["press control+fn+up"]),
    ("Put the terminal at the bottom.", ['open "Terminal"', "press control+fn+down"]),
    ("Make Chrome full screen.", [CHROME, "press control+cmd+f"]),
    ("Make it smaller.", ["resize front shrink"]),
    ("Make this a little bigger.", ["resize front grow"]),
    ("Minimise this for now.", ["press cmd+m"]),
    ("Keep Chrome on the right.", [CHROME, RIGHT]),
    ("Open Terminal on the bottom half.", ['open "Terminal"', "press control+fn+down"]),
    ("Fill the desktop with this window.", ["press control+fn+f"]),
    ("Put the window back how it was.", ["press control+fn+r"]),
    ("Set it back to the default value.", None),
    ("Put it back to the previous version.", None),
    ("Bring Chrome to the front.", [CHROME]),
    ("Hide the others.", ["press cmd+option+h"]),
    ("Give this the bottom half.", ["press control+fn+down"]),
    ("Give IntelliJ the left two thirds.", ["resize left 67"]),
    ("Give Chrome the top half.", [CHROME, "press control+fn+up"]),
    ("Put the window back to its original size.", ["press control+fn+r"]),
    ("Is Chrome in the top half?", None),
    ("Chrome is in the bottom half.", None),
    ("Restore the window I just closed.", None),
    ("Move this to the top.", None),
    ("Put milk on the left.", None),
])
def test_windows(text, want):
    assert phrases.run(text, IDE) == want


def test_every_other_way_leads_to_a_command():
    from freefall import other_words

    for table, app in ((other_words._IN_IDE, IDE), (other_words._ANYWHERE, NOTES)):
        for command, said in table.items():
            want = phrases.run(command, app)
            assert want, command
            for text in said.split("|"):
                assert phrases.run(text + ".", app) == want, text


def test_typing_and_enter_stay_with_the_app():
    from freefall import instant

    intent = instant.match("Type git push and press enter.", names=phrases.APPS, spoken=True, drive=True, platform="macos", app=phrases.TERM)
    assert [(i.kind, i.app) for i in intent.parts] == [("type", phrases.TERM), ("press", phrases.TERM)]
