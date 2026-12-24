"""Hundreds of ways to say the basic commands, each with the one right action.

Score it: python tests/voice_corpus.py -v
"""

from everyday_phrases import CLAUDE, GOOGLE, IDE, NOTES, TERM, WEB, go, key, run

ALL = (IDE, WEB, NOTES)


def rows(apps, want, said):
    apps = (apps,) if isinstance(apps, str) else apps
    return [(phrase, app, want) for phrase in said.split("|") for app in apps]


IJ, CHROME = go("IntelliJ IDEA Ultimate"), go("Google Chrome")
CORPUS = [
    # Editing, anywhere
    *rows(ALL, key("cmd+s"), "save|save it|save this|save the file|save changes|save my changes|save this document"),
    *rows(ALL, key("cmd+z"), "undo|undo that|undo this|undo it|undo the last change"),
    *rows(ALL, key("cmd+shift+z"), "redo|redo that|redo it"),
    *rows(ALL, key("cmd+c"), "copy|copy this|copy that|copy it|copy the selection|copy the text"),
    *rows(ALL, key("cmd+v"), "paste|paste it|paste this|paste here|paste that"),
    *rows(ALL, key("cmd+x"), "cut|cut this|cut it"),
    *rows(ALL, key("cmd+a"), "select all|select everything|select all the text"),
    *rows(ALL, key("return"), "press enter|press return|hit enter|enter"),
    *rows(ALL, key("escape"), "press escape|escape|hit escape"),
    *rows(ALL, key("tab"), "press tab"),
    *rows(ALL, key("cmd+f"), "find|open find"),
    # Moving
    *rows(ALL, ["scroll 600 400 0 360"], "scroll down|scroll down please|go down|move down|come down"),
    *rows(ALL, ["scroll 600 400 0 -360"], "scroll up|go up|move up"),
    *rows(ALL, ["scroll 600 400 0 120"], "scroll down a little|scroll down a bit|scroll down slowly|scroll a little down"),
    *rows(ALL, ["scroll 600 400 0 -120"], "scroll up a little|scroll up a bit|scroll up slowly"),
    *rows(ALL, ["scroll 600 400 0 960"], "scroll down a lot"),
    *rows(ALL, ["scroll 600 400 0 680"], "page down|scroll down one page|go down one page|scroll one page down|next page"),
    *rows(ALL, ["scroll 600 400 0 -680"], "page up|scroll up one page|go up one page"),
    *rows(WEB, key("cmd+down"), "scroll to the bottom|go to the bottom|go to the end of the page|scroll to bottom|scroll all the way down"),
    *rows(WEB, key("cmd+up"), "scroll to the top|go to the top|go to the top of the page|scroll to top|scroll all the way up"),
    *rows(ALL, key("cmd+="), "zoom in|make the text bigger"),
    *rows(ALL, key("cmd+-"), "zoom out|make the text smaller"),
    # Mac
    *rows(ALL, key("volumeup") * 2, "volume up|turn up the volume|increase the volume|increase volume|turn the volume up|louder|raise the volume"),
    *rows(ALL, key("volumedown") * 2, "volume down|turn down the volume|decrease the volume|reduce the volume|lower the volume|turn the volume down"),
    *rows(ALL, key("mute"), "mute|unmute|mute the sound|mute my mac"),
    *rows(ALL, key("cmd+shift+3"), "take a screenshot|screenshot|take screenshot|capture the screen"),
    *rows(ALL, key("control+up"), "show all windows|mission control|show all my windows|open mission control"),
    *rows(ALL, key("control+right"), "next desktop|go to the next desktop"),
    *rows(ALL, key("control+left"), "previous desktop|go to the previous desktop"),
    *rows(ALL, key("cmd+m"), "minimize|minimize this|minimize this window|minimize the window|minimise this window"),
    *rows(ALL, key("control+cmd+f"), "make it full screen|full screen|go full screen|exit full screen|make this full screen|fullscreen"),
    *rows(ALL, key("cmd+grave"), "next window|switch window"),
    *rows(ALL, key("cmd+space"), "open spotlight|spotlight|spotlight search"),
    *rows(ALL, key("cmd+tab"), "switch apps|switch app|previous app|go to the previous app|last app"),
    *rows((IDE, NOTES), key("cmd+w"), "close this window|close the window|close window|close this"),
    *rows(WEB, key("cmd+shift+w"), "close this window|close the window|close window"),
    # Apps
    *rows((WEB, NOTES), IJ, "open IntelliJ|open IntelliJ IDEA|switch to IntelliJ|go to IntelliJ|launch IntelliJ|start IntelliJ|"
          "bring up IntelliJ|show IntelliJ|open the IntelliJ|open intelligent|IntelliJ|take me to IntelliJ|open IntelliJ again|"
          "open Intelli J|open intellij idea app|open up IntelliJ|show me IntelliJ"),
    *rows((IDE, NOTES), CHROME, "open Chrome|open Google Chrome|switch to Chrome|go to Chrome|launch Chrome|start Chrome|"
          "bring up Chrome|show Chrome|open the Chrome|Chrome|go back to Chrome|open the browser|open my browser|open Google chrome browser"),
    *rows(ALL, go("Claude"), "open Claude|switch to Claude|go to Claude|open Cloud|open the Claude app|launch Claude|open Clod|open clawed"),
    *rows((IDE, WEB), go("Terminal"), "open terminal|open the terminal|switch to terminal|launch terminal")[1:],
    *rows((IDE, WEB), go("Notes"), "open Notes|open my notes|open nodes|open the Notes app|switch to Notes|launch Notes"),
    *rows(ALL, go("Finder"), "open Finder|switch to Finder|open the finder|show finder"),
    *rows(ALL, go("Slack"), "open Slack|go to Slack|switch to Slack|open slack please|open Slack app"),
    *rows(ALL, go("WhatsApp"), "open WhatsApp|open what's app|open Whats App|go to WhatsApp"),
    *rows(ALL, go("RustDesk"), "open RustDesk|open Rust Desk|open Rush Desk|open Rust disk|open rusted disk"),
    *rows(ALL, go("Calculator"), "open Calculator|open the calculator|launch calculator"),
    *rows(ALL, go("Calendar"), "open Calendar|open my calendar|show my calendar|go to calendar"),
    *rows(ALL, go("Spotify"), "open Spotify|launch Spotify|go to Spotify"),
    *rows(ALL, go("Mail"), "open Mail|open the mail app"),
    *rows(ALL, go("System Settings"), "open settings|open system settings|open the settings|go to settings"),
    *rows(ALL, go("Visual Studio Code"), "open VS Code|open Visual Studio Code|open the VS code|open vscode"),
    *rows(ALL, go("Microsoft Word"), "open Word|open Microsoft Word"),
    *rows(ALL, go("Safari"), "open Safari|go to Safari"),
    *rows(ALL, go("Downloads"), "open Downloads"),
    *rows(ALL, go("downloads"), "open the downloads folder|open my downloads|show my downloads"),
    *rows(ALL, go("desktop"), "open the desktop folder"),
    *rows(ALL, go("documents"), "open my documents|open the documents folder"),
    *rows((IDE, WEB), go("Notes") + key("cmd+q"), "close Notes|quit Notes|close the Notes app|exit Notes|close this Notes"),
    *rows((IDE, NOTES), CHROME + key("cmd+q"), "close Chrome|quit Chrome|close Google Chrome|close the Chrome"),
    *rows((IDE, WEB), go("Notes") + key("cmd+m"), "minimize Notes|minimize the Notes"),
    *rows((IDE, WEB), go("Notes") + key("cmd+h"), "hide Notes"),
    # Places on the web
    *rows(ALL, go("https://mail.google.com"), "open Gmail|go to Gmail|open my Gmail|check my Gmail"),
    *rows(ALL, go("https://github.com"), "open GitHub|go to GitHub"),
    *rows(ALL, go("https://www.youtube.com"), "open YouTube|go to YouTube"),
    *rows(ALL, go("http://localhost:8080"), "open localhost 8080|open local host 8080|go to localhost 8080"),
    *rows(ALL, go(GOOGLE + "kafka+consumer+groups"), "search for kafka consumer groups|google kafka consumer groups|"
          "search kafka consumer groups on Google|search Google for kafka consumer groups|look up kafka consumer groups"),
    # Browser
    *rows(WEB, key("cmd+t"), "new tab|open a new tab|open new tab|new tab please"),
    *rows(WEB, key("cmd+w"), "close tab|close this tab|close the tab|close current tab"),
    *rows(WEB, key("control+tab"), "next tab|go to next tab|go to the next tab|switch to the next tab"),
    *rows(WEB, key("control+shift+tab"), "previous tab|go to the previous tab|go to previous tab"),
    *rows(WEB, key("cmd+["), "go back|back|go back one page|previous page"),
    *rows(WEB, key("cmd+]"), "go forward|go forward one page"),
    *rows(WEB, key("cmd+r"), "refresh|reload|refresh the page|reload the page|refresh this page|reload this page"),
    *rows(WEB, key("cmd+shift+r"), "hard refresh|hard reload"),
    *rows(WEB, key("cmd+shift+t"), "reopen the closed tab|reopen closed tab|open the last closed tab|reopen the last tab"),
    *rows(WEB, key("cmd+1"), "first tab|open the first tab|go to the first tab|go to tab 1|go to tab one"),
    *rows(WEB, key("cmd+2"), "second tab|go to the second tab|switch to the second tab|go to tab two"),
    *rows(WEB, key("cmd+3"), "third tab|go to the third tab"),
    *rows(WEB, key("cmd+9"), "last tab|go to the last tab"),
    *rows(WEB, key("cmd+l"), "go to the address bar|address bar|focus the address bar|click the address bar|click on the address bar|url bar"),
    *rows(WEB, key("cmd+shift+n"), "open incognito window|incognito window|new incognito window|private window|open incognito"),
    *rows(WEB, key("cmd+y"), "show history|open history|open my history"),
    *rows(WEB, key("cmd+option+i"), "open developer tools|open dev tools|developer tools"),
    *rows(WEB, key("cmd+d"), "bookmark this page|bookmark this"),
    *rows(WEB, key("cmd+n"), "new window|open a new window"),
    # IntelliJ: run and debug
    *rows(IDE, key("control+r"), "run|run it|run this|run the app|run the application|run the project|run the program|run my app|start the app|run the code"),
    *rows(IDE, key("control+shift+r"), "run this test|run this file|run the test|run this class|run this method|run the current test"),
    *rows(IDE, key("control+d"), "debug|debug it|debug the app|start debugging|debug this|start the debugger|debug the project"),
    *rows(IDE, key("cmd+f2"), "stop the app|stop debugging|stop the program|stop running|stop the application|stop the server"),
    *rows(IDE, key("f8"), "step over|step over this|next step"),
    *rows(IDE, key("f7"), "step into|step in|step into this|step into the method"),
    *rows(IDE, key("shift+f8"), "step out|step out of this method"),
    *rows(IDE, key("cmd+option+r"), "resume|resume the program|continue debugging|resume debugging|continue"),
    *rows(IDE, key("cmd+f8"), "add a breakpoint|toggle breakpoint|remove the breakpoint|put a breakpoint here|add break point|set a breakpoint|add a breakpoint here"),
    *rows(IDE, key("cmd+f9"), "build|build the project|build project|compile|compile the project|build it"),
    # IntelliJ: find your way
    *rows(IDE, ["press cmd+l", "wait 400", 'type "42"', "press return"], "go to line 42|go to line number 42|line 42|jump to line 42|check the 42 line|open line 42|go to the line 42"),
    *rows(IDE, key("option+f7"), "find usages|find usages of this method|show usages|where is this used|find the usages|find references|show references|find all references"),
    *rows(IDE, key("cmd+b"), "go to definition|go to the definition|go to declaration|open the definition|show the definition|open this method|go to this method"),
    *rows(IDE, key("cmd+option+b"), "go to implementation|show implementations|go to the implementation|show the implementation"),
    *rows(IDE, key("cmd+["), "go back|back|go back to the previous place"),
    *rows(IDE, key("cmd+shift+f"), "find in files|search in files|search the project|search the whole project|find in the project|search everywhere in the project"),
    *rows(IDE, key("cmd+r"), "find and replace|replace"),
    *rows(IDE, key("cmd+o"), "go to class|open a class|find a class|search for a class|find class"),
    *rows(IDE, key("cmd+shift+o"), "go to file|open a file|find a file|find file|search for a file|open file"),
    *rows(IDE, key("cmd+e"), "recent files|open recent files|show recent files|show the recent files"),
    *rows(IDE, key("cmd+f12"), "show the methods|file structure|show file structure|show the structure|show all methods"),
    *rows(IDE, key("cmd+1"), "show the project|show project files|show the project files|open the project files|show the project tree"),
    *rows(IDE, key("option+f12"), "show the terminal|hide the terminal"),
    *rows(IDE, key("cmd+shift+]"), "next tab|next file|go to the next tab"),
    *rows(IDE, key("cmd+shift+["), "previous tab|previous file|go to the previous tab"),
    *rows(IDE, key("cmd+w"), "close this file|close the file|close file|close this tab|close the tab"),
    *rows(IDE, key("f2"), "next error|go to the next error|show the next error|go to the error"),
    *rows(IDE, key("cmd+shift+a"), "find action|search actions|open find action"),
    # IntelliJ: change the code
    *rows(IDE, key("shift+f6"), "rename|rename this|rename this variable|rename the method|rename this class|rename this file"),
    *rows(IDE, key("cmd+option+l"), "format the code|format code|reformat the code|format this file|format this|reformat the file|format my code"),
    *rows(IDE, key("control+option+o"), "optimize imports|optimise imports|clean up the imports|remove unused imports"),
    *rows(IDE, key("cmd+/"), "comment this line|comment the line|comment this|uncomment this line|comment this out|uncomment this|comment it out"),
    *rows(IDE, key("cmd+d"), "duplicate this line|duplicate the line|duplicate line"),
    *rows(IDE, key("cmd+option+m"), "extract method|extract a method|extract this method"),
    *rows(IDE, key("cmd+option+v"), "extract variable|extract a variable"),
    *rows(IDE, key("cmd+n"), "generate code|generate|generate getters and setters|generate a constructor"),
    *rows(IDE, key("option+return"), "quick fix|show quick fixes|show suggestions|show the quick fix"),
    *rows(IDE, key("cmd+k"), "commit|commit my changes|commit the changes|commit this|commit the code|commit code"),
    *rows(IDE, key("cmd+shift+k"), "push|push my changes|push the changes|push it|push the code|push my commits"),
    *rows(IDE, key("cmd+t"), "pull|pull the changes|update the project|pull the latest code|pull the latest changes|git pull"),
    # Terminal and Claude
    *rows(TERM, key("control+l"), "clear the terminal|clear the screen|clear|clear terminal"),
    *rows(TERM, key("control+c"), "stop the command|cancel the command|stop this command|control c|press control c"),
    *rows(TERM, key("cmd+t"), "new tab|open a new tab"),
    *rows(CLAUDE, key("cmd+n"), "new chat|open a new chat|start a new chat|new conversation|new session"),
]
CORPUS = list(dict.fromkeys((p, a, tuple(w)) for p, a, w in CORPUS))
FRAMES = ("{}.", "Please {}.", "Can you {}?", "{} please.", "Okay, {}.", "{} now.", "Can you please {}?", "Hey Freefall, {}.")


def said(phrase, frame):
    text = frame.format(phrase)
    return text[0].upper() + text[1:]


def score(frames=FRAMES[:1]):
    return [
        (said(p, f), a, list(w), got)
        for p, a, w in CORPUS for f in frames
        if not (f == "{} now." and "google.com/search" in w[0])  # "now" may be part of what to look up
        if (got := run(said(p, f), a)) != list(w)
    ]


if __name__ == "__main__":
    import sys

    for frames in (FRAMES[:1], FRAMES):
        bad = score(frames)
        total = len(CORPUS) * len(frames)
        print(f"{total - len(bad)} of {total} right; {sum(b[3] is not None for b in bad)} wrong action")
        if "-v" in sys.argv:
            for b in bad[:400]:
                print("  ", b[0], "|", b[1][:8], "| want", b[2], "| got", b[3])
        if len(bad) > 40:
            break
