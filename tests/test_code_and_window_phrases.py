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


TOP_RIGHT, BOTTOM_RIGHT = "press control+fn+up+right", "press control+fn+down+right"
CLAUDE, LEETCODE = 'open "Claude"', 'open "https://leetcode.com"'
PRACTICE = [CLAUDE, BOTTOM_RIGHT, CHROME, TOP_RIGHT, LEETCODE, IJ, LEFT]
INTERVIEW = [CLAUDE, "press cmd+h", CHROME, RIGHT, LEETCODE, IJ, LEFT]


@pytest.mark.parametrize(("text", "want"), [
    ("Start practice.", PRACTICE), ("Start my practice.", PRACTICE), ("Start practise.", PRACTICE), ("Practice mode.", PRACTICE),
    ("Let's start practice.", PRACTICE), ("Start coding practice.", PRACTICE),
    ("Start interview practice.", INTERVIEW), ("Start practice without Claude.", INTERVIEW), ("Interview mode.", INTERVIEW),
    ("Start practice without cloud.", INTERVIEW),
    ("Practice.", None), ("Start coding.", None), ("I start practice tomorrow.", None), ("Start practicing Java.", None),
    ("My practice session.", None), ("My practice mode.", None), ("Chrome is on the top and Terminal is on the bottom.", None),
    ("Do not start practice.", None), ("How do I start practice?", None), ("Start the interview.", None),
    ("IntelliJ on the left, Chrome top right and Claude bottom right.", [IJ, LEFT, CHROME, TOP_RIGHT, CLAUDE, BOTTOM_RIGHT]),
    ("Chrome on top and Terminal on the bottom.", [CHROME, "press control+fn+up", 'open "Terminal"', "press control+fn+down"]),
    ("Put Chrome in the top right corner.", [CHROME, TOP_RIGHT]),
    ("Give Chrome the bottom left corner.", [CHROME, "press control+fn+down+left"]),
    ("Snap Chrome to the upper left.", [CHROME, "press control+fn+up+left"]),
    ("Send this window to the lower right.", [BOTTOM_RIGHT]), ("Top right corner.", [TOP_RIGHT]),
    ("Foot Chrome in the top left corner.", [CHROME, "press control+fn+up+left"]),
    ("Put IntelliJ on the left, half Chrome top right and Claude bottom right.", [IJ, LEFT, CHROME, TOP_RIGHT, CLAUDE, BOTTOM_RIGHT]),
    ("Good job on the right side.", None), ("Highlight the important line.", None),
    ("Put this in the top right corner.", [TOP_RIGHT]),
    ("Put this in the top right.", None), ("Click the top right corner.", None), ("What is in the top right corner?", None),
    ("Chrome left, Notes top left.", None), ("Chrome top right and Chrome bottom right.", None),
    ("Put the button in the top right corner.", None),
])
def test_corners_and_practice(text, want):
    assert phrases.run(text, IDE) == want


@pytest.mark.parametrize(("text", "want"), [
    ("Type camel case customer account service.", "customerAccountService"),
    ("Type camel case, customer account service.", "customerAccountService"),
    ("Type customer account service in camel case.", "customerAccountService"),
    ("Type Pascal case order service.", "OrderService"), ("Type snake case customer id please.", "customer_id"),
    ("Type constant case max retry count.", "MAX_RETRY_COUNT"), ("Right camel case order id.", "orderId"),
    ("Camel case order id.", "orderId"), ("Type camel case is active.", "isActive"), ("Type camel case HTTP client.", "httpClient"),
    ("Type camel case CustomerAccountService.", "customerAccountService"), ("Type camel case address line 2.", "addressLine2"),
    ("Type camel case convert to json.", "convertToJson"),
    # Without a case the words stay as spoken
    ("Type customer account service.", "customer account service"), ("Type camel case.", "camel case"),
    ("Type the words camel case customer.", "camel case customer"), ('Type "camel case order id".', "orderId"),  # Whisper adds the quotes
    ('Type Pascal Case Binary Search "Tree"', "BinarySearchTree"), ("Type fascal case binary search tree.", "BinarySearchTree"),
    ("Type camel cases valid palindrome.", "isValidPalindrome"), ("Put total order amount in camel case.", "totalOrderAmount"),
    ("Type in sufficient funds exception in Pascal case.", "InsufficientFundsException"),
    ("Type the words order id in camel case.", "order id in camel case"), ('Type "turn right, half way".', "turn right, half way"),
    ("In camel case we use capitals.", None), ("Camel case we use for variables.", None),
    ("Type camel case order id in Notes for me.", None),
    ("Camel case is better.", None), ("What is camel case?", None), ("Do not type camel case order id.", None),
    ("Type camel case order id in Notes.", None), ("Type camel case order id, then go to the next line.", None),
])
def test_names_in_code(text, want):
    assert phrases.run(text, IDE) == (want and [f'type "{want}"'])
    if want and text.startswith("Type"):
        assert phrases.run(text, NOTES) in ([f'type "{want}"'], None)


def test_a_name_and_enter():
    assert phrases.run("Type camel case find by id and press enter.", IDE) == ['type "findById"', "press return"]
    assert phrases.run("Camel case order id.", NOTES) is None


@pytest.mark.parametrize(("text", "keys", "times"), [
    ("Select previous word.", "option+shift+left", 1), ("Select the next word.", "option+shift+right", 1),
    ("Select the last three words.", "option+shift+left", 3), ("Select the next 2 words.", "option+shift+right", 2),
    ("Highlight the last two words.", "option+shift+left", 2), ("Select four words back.", "option+shift+left", 4),
    ("Highlight two words forward.", "option+shift+right", 2), ("Highlight back to the beginning of this line.", "cmd+shift+left", 1),
    ("Select to the start of the line.", "cmd+shift+left", 1), ("Select to the end of the line.", "cmd+shift+right", 1),
])
def test_selecting(text, keys, times):
    for app in (IDE, NOTES, WEB):
        assert phrases.run(text, app) == key(keys) * times
    assert phrases.run(text, phrases.TERM) is None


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
