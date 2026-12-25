"""What people say to Freefall, and what should happen at once.

(phrase, app in front, expected lines). MODEL: no instant command, the request
goes to the model on purpose. Score it: python tests/everyday_phrases.py
"""

IDE, WEB, NOTES, TERM, CLAUDE = "IntelliJ IDEA Ultimate", "Google Chrome", "Notes", "Terminal", "Claude"
MODEL = None
APPS = (
    "Notes", "Google Chrome", "Safari", "Calculator", "Mail", "Claude", "Microsoft Word", "RustDesk", "Finder",
    "Freefall", "System Settings", "Spotify", "WhatsApp", "Messages", "Photos", "Calendar", "Terminal",
    "IntelliJ IDEA CE", "IntelliJ IDEA Ultimate", "Visual Studio Code", "Slack",
)


def key(chord):
    return ["press " + chord]


def box(chord, name):
    return ["press " + chord, "wait 500", f'type "{name}"', "wait 900", "press return"]


def go(name):
    return [f'open "{name}"']


GOOGLE = "https://www.google.com/search?q="

DEVELOPER = [
    # Any app
    ("Save.", IDE, key("cmd+s")),
    ("Save this file.", IDE, key("cmd+s")),
    ("Can you save it?", NOTES, key("cmd+s")),
    ("Redo.", IDE, key("cmd+shift+z")),
    ("Redo that.", NOTES, key("cmd+shift+z")),
    ("Undo.", IDE, key("cmd+z")),
    ("Cut this.", IDE, key("cmd+x")),
    ("Copy that.", IDE, key("cmd+c")),
    ("Paste it.", IDE, key("cmd+v")),
    ("Select all.", IDE, key("cmd+a")),
    # Run and debug
    ("Run.", IDE, key("control+r")),
    ("Run the app.", IDE, key("control+r")),
    ("Run the project please.", IDE, key("control+r")),
    ("Debug.", IDE, key("control+d")),
    ("Debug the app.", IDE, key("control+d")),
    ("Start debugging.", IDE, key("control+d")),
    ("Stop.", IDE, MODEL),  # stops Freefall itself, before any match
    ("Stop the app.", IDE, key("cmd+f2")),
    ("Stop debugging.", IDE, key("cmd+f2")),
    ("Step over.", IDE, key("f8")),
    ("Step into.", IDE, key("f7")),
    ("Step out.", IDE, key("shift+f8")),
    ("Resume the program.", IDE, key("cmd+option+r")),
    ("Add a breakpoint.", IDE, key("cmd+f8")),
    ("Build the project.", IDE, key("cmd+f9")),
    # Find your way in the code
    ("Go to line 42.", IDE, ["press cmd+l", "wait 400", 'type "42"', "press return"]),
    ("Go to line one hundred.", IDE, ["press cmd+l", "wait 400", 'type "100"', "press return"]),
    ("Go to line.", IDE, key("cmd+l")),
    ("Find usages.", IDE, key("option+f7")),
    ("Find usages of this method.", IDE, key("option+f7")),
    ("Go to definition.", IDE, key("cmd+b")),
    ("Go to declaration.", IDE, key("cmd+b")),
    ("Go to implementation.", IDE, key("cmd+option+b")),
    ("Go back.", IDE, key("cmd+[")),
    ("Go forward.", IDE, key("cmd+]")),
    ("Find.", IDE, key("cmd+f")),
    ("Find and replace.", IDE, key("cmd+r")),
    ("Find in files.", IDE, key("cmd+shift+f")),
    ("Search the whole project.", IDE, key("cmd+shift+f")),
    ("Open a class.", IDE, key("cmd+o")),
    ("Go to class.", IDE, key("cmd+o")),
    ("Go to file.", IDE, key("cmd+shift+o")),
    ("Recent files.", IDE, key("cmd+e")),
    ("Open recent files.", IDE, key("cmd+e")),
    ("Show the project files.", IDE, key("cmd+1")),
    ("Show the terminal.", IDE, key("option+f12")),
    ("Next tab.", IDE, key("cmd+shift+]")),
    ("Previous tab.", IDE, key("cmd+shift+[")),
    # Change the code
    ("Rename.", IDE, key("shift+f6")),
    ("Rename this variable.", IDE, key("shift+f6")),
    ("Format the code.", IDE, key("cmd+option+l")),
    ("Reformat this file.", IDE, key("cmd+option+l")),
    ("Optimize imports.", IDE, key("control+option+o")),
    ("Comment this line.", IDE, key("cmd+/")),
    ("Duplicate this line.", IDE, key("cmd+d")),
    ("Extract method.", IDE, key("cmd+option+m")),
    ("Generate code.", IDE, key("cmd+n")),
    # Asks first (test_everyday_phrases.py)
    ("Commit.", IDE, key("cmd+k")),
    ("Commit my changes.", IDE, key("cmd+k")),
    ("Push.", IDE, key("cmd+shift+k")),
    ("Close this file.", IDE, key("cmd+w")),
    # Apps and pages
    ("Open IntelliJ.", WEB, go("IntelliJ IDEA Ultimate")),
    ("Switch to IntelliJ.", WEB, go("IntelliJ IDEA Ultimate")),
    ("Open the terminal.", WEB, go("Terminal")),
    ("Open VS Code.", WEB, go("Visual Studio Code")),
    ("Open localhost 8080.", WEB, go("http://localhost:8080")),
    ("Open developer tools.", WEB, key("cmd+option+i")),
    ("Hard refresh.", WEB, key("cmd+shift+r")),
    ("Clear the terminal.", TERM, key("control+l")),
    ("New tab.", TERM, key("cmd+t")),
    # For the model
    ("Open OrderService class.", IDE, box("cmd+o", "OrderService")),
    ("Open the order service file.", IDE, box("cmd+shift+o", "OrderService")),
    ("Open order service.", IDE, MODEL),
    ("Git status.", TERM, MODEL),
    ("Why does this test fail?", IDE, MODEL),
    ("Write a unit test for this class.", IDE, MODEL),
    ("Explain this error.", IDE, MODEL),
    ("Run the tests in this file.", IDE, key("control+shift+r")),
    ("Commit and push.", IDE, MODEL),
    ("Rename this to order id.", IDE, MODEL),
]

GENERAL = [
    # Apps
    ("Open WhatsApp.", WEB, go("WhatsApp")),
    ("WhatsApp.", WEB, go("WhatsApp")),
    ("Spotify.", WEB, go("Spotify")),
    ("Chrome.", NOTES, go("Google Chrome")),
    ("Open my calendar.", WEB, go("Calendar")),
    ("Go to Photos.", WEB, go("Photos")),
    ("Take me to Mail.", WEB, go("Mail")),
    ("Close Spotify.", WEB, go("Spotify") + key("cmd+q")),
    ("Open settings.", WEB, go("System Settings")),
    ("Open Downloads.", WEB, go("Downloads")),
    ("Open Notes and Chrome.", WEB, go("Notes") + go("Google Chrome")),
    ("Hide Notes.", WEB, go("Notes") + key("cmd+h")),
    # Browser
    ("New tab.", WEB, key("cmd+t")),
    ("Close this tab.", WEB, key("cmd+w")),
    ("Reopen the last tab.", WEB, key("cmd+shift+t")),
    ("Next tab.", WEB, key("control+tab")),
    ("Previous tab.", WEB, key("control+shift+tab")),
    ("Third tab.", WEB, key("cmd+3")),
    ("Go to the first tab.", WEB, key("cmd+1")),
    ("Last tab.", WEB, key("cmd+9")),
    ("Open a private window.", WEB, key("cmd+shift+n")),
    ("Open an incognito window.", WEB, key("cmd+shift+n")),
    ("New window.", WEB, key("cmd+n")),
    ("Go back.", WEB, key("cmd+[")),
    ("Reload the page.", WEB, key("cmd+r")),
    ("Find on this page.", WEB, key("cmd+f")),
    ("Bookmark this page.", WEB, key("cmd+d")),
    ("Show my history.", WEB, key("cmd+y")),
    ("Zoom in.", WEB, key("cmd+=")),
    ("Scroll down.", WEB, ["scroll 600 400 0 360"]),
    # Windows and screen
    ("Put Chrome on the left.", WEB, go("Google Chrome") + key("control+fn+left")),
    ("Move this window to the right.", WEB, key("control+fn+right")),
    ("Notes on the left and Chrome on the right.", WEB,
     go("Notes") + key("control+fn+left") + go("Google Chrome") + key("control+fn+right")),
    ("Minimize this window.", WEB, key("cmd+m")),
    ("Make it full screen.", WEB, key("control+cmd+f")),
    ("Exit full screen.", WEB, key("control+cmd+f")),
    ("Show all windows.", WEB, key("control+up")),
    ("Next desktop.", WEB, key("control+right")),
    ("Go to the next desktop.", WEB, key("control+right")),
    ("Go to the previous desktop.", WEB, key("control+left")),
    ("Next window.", WEB, key("cmd+grave")),
    # Sound, pictures, printing
    ("Volume up.", WEB, key("volumeup") * 2),
    ("Volume down.", WEB, key("volumedown") * 2),
    ("Mute.", WEB, key("mute")),
    ("Unmute.", WEB, key("mute")),
    ("Mute the sound.", WEB, key("mute")),
    ("Take a screenshot.", WEB, key("cmd+shift+3")),
    ("Screenshot.", WEB, key("cmd+shift+3")),
    ("Take a screenshot of part of the screen.", WEB, key("cmd+shift+4")),
    ("Print this page.", WEB, key("cmd+p")),
    # The web
    ("Search for flights to Hyderabad.", WEB, go(GOOGLE + "flights+to+Hyderabad")),
    ("Search Google for Kafka.", WEB, go(GOOGLE + "Kafka")),
    ("Look up the weather.", WEB, go(GOOGLE + "the+weather")),
    ("Search YouTube for Telugu songs.", WEB, go("https://www.youtube.com/results?search_query=Telugu+songs")),
    ("Open YouTube.", WEB, go("https://www.youtube.com")),
    ("Open Netflix.", WEB, go("https://www.netflix.com")),
    ("Open Amazon.", WEB, go("https://www.amazon.com")),
    ("Open Gmail.", WEB, go("https://mail.google.com")),
    ("Open my Gmail.", WEB, go("https://mail.google.com")),
    ("Check my Gmail.", WEB, go("https://mail.google.com")),
    ("Show my unread emails.", WEB, go("https://mail.google.com/mail/u/0/#search/is%3Aunread")),
    # Claude
    ("Open Claude.", WEB, go("Claude")),
    ("Open Claude Code.", WEB, go("https://claude.ai/code")),
    ("Open Claude chat.", WEB, go("https://claude.ai/new")),
    ("Ask Claude what is Kafka.", WEB, go("https://claude.ai/new?q=what+is+Kafka")),
    ("Tell Claude to explain Kafka.", WEB, go("https://claude.ai/new?q=explain+Kafka")),
    ("Open Claude and ask what is Kafka.", WEB, go("https://claude.ai/new?q=what+is+Kafka")),
    ("Go to Claude and search for Kafka.", WEB, go("https://claude.ai/new?q=search+for+Kafka")),
    ("Ask Claude Code why does this test fail.", WEB, go("https://claude.ai/code?q=why+does+this+test+fail")),
    ("New chat.", CLAUDE, key("cmd+n")),
    ("Show me a diagram of how Kafka works.", WEB,
     go("https://claude.ai/new?q=Draw+a+diagram+of+how+Kafka+works")),
    # For the model
    ("What is this?", WEB, MODEL),
    ("What is Kafka?", WEB, MODEL),
    ("I want to learn about Kafka.", WEB, MODEL),
    ("Tell me about black holes.", WEB, MODEL),
    ("Explain that in simple words.", WEB, MODEL),
    ("Draw a diagram of this.", WEB, MODEL),
    ("Reply to Priya that I am late.", WEB, MODEL),
    ("Lock the screen.", WEB, MODEL),
    ("Open Wi-Fi settings.", WEB, MODEL),
    ("Turn down the brightness.", WEB, MODEL),
]

# Near misses. Anything instant here is a wrong action.
MUST_NOT = [
    ("My resume.", IDE),
    ("The commit.", IDE),
    ("Draw a diagram of our payroll network without using Claude.", WEB),
    ("Run.", NOTES), ("Commit.", NOTES), ("Push.", WEB), ("Debug.", WEB), ("Rename.", WEB), ("Stop.", NOTES),
    ("Go to line 42.", WEB), ("Third tab.", IDE), ("Private window.", NOTES), ("New chat.", WEB),
    ("Clear the terminal.", NOTES), ("Run.", None), ("Commit.", None),
    ("Don't save.", NOTES), ("Never commit that.", IDE), ("Do not run it.", IDE), ("I said save.", NOTES),
    ("How do I commit?", IDE), ("What does redo do?", NOTES), ("Can you explain how to cut?", NOTES),
    ('"Save".', NOTES), ("Write commit.", NOTES), ("Tell Sam to run the app.", IDE),
    ("Save and close.", NOTES), ("Cut and send.", NOTES), ("Run then commit.", IDE), ("Save it as a PDF.", NOTES),
    ("Save the date for Priya.", NOTES), ("Push the meeting to Friday.", WEB), ("Commit to the plan.", IDE),
    ("Open Notes or Mail.", WEB), ("Open the second email.", WEB), ("Open recent orders.", WEB),
    ("Open localhost 99999.", WEB), ("Open Priya's file.", WEB), ("Music for studying.", WEB),
    ("Close other tabs.", WEB), ("Close all tabs.", WEB), ("Delete my unread emails.", WEB),
    ("Send this to Claude.", WEB), ("Give this to Claude.", WEB), ("Print and sign.", NOTES),
]


def score(phrases, run):
    right, wrong, missed = 0, [], []
    for text, app, want in phrases:
        got = run(text, app)
        if got == want:
            right += 1
        else:
            (missed if got is None else wrong).append((text, app, got))
    return right, wrong, missed


def run(text, app):
    from freefall import instant

    intent = instant.match(text, platform="macos", spoken=True, drive=True, names=APPS, app=app,
                           browser=lambda: "/Applications/Google Chrome.app")
    return instant.plan(intent, 1200, 800) if intent else None


if __name__ == "__main__":
    import sys

    for title, phrases in (("Developer", DEVELOPER), ("Everyday", GENERAL),
                           ("Must not match", [(t, a, None) for t, a in MUST_NOT])):
        right, wrong, missed = score(phrases, run)
        print(f"{title}: {right} of {len(phrases)} right, {len(wrong)} wrong action, {len(missed)} missed")
        if "-v" in sys.argv:
            for item in wrong + missed:
                print("   ", *item)
