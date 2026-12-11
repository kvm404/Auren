# Plan: WhatsApp and Discord in one step

Status: built and checked on the real apps on `chat-support` (abu side: `chat-apps` in auren-browser-use, which it needs: row refs and `observe: false`; an older abu still works, only slower and without clicks on unread chat rows).

## Goal

"Send hello to Sam on Discord" is one tool call: find where the user has the app, open exactly that chat,
send, and show it. Today it is four to nine calls, each a round trip to the model, with refused clicks on
WhatsApp.

Done means: one `chat_send` call for a send and one `chat_open` for opening or reading; the wrong chat is
never written to; the app's window is in front afterwards; under 8 s from end of speech with the app open.

## Scope

- WhatsApp Web and Discord Web, through abu (`browser.use = "abu"`). Without abu nothing changes: the chat
  tools are not offered.
- A desktop app (no browser tab to work in) is only brought to the front; the brain then uses screen control.
- Not here: calls and voice channels, other chat services.

## Finding the app (`hands/chat.py`)

First hit wins:

1. A tab on the app's site that Auren holds, or a web-app window, or an ordinary tab (claimed, never closed:
   a second copy of WhatsApp Web would take the first one over).
2. A web-app window or desktop-app window that abu can't reach: bring it to the front, use screen control.
3. Nothing open: the user's web app launcher (with its own flags, such as the browser profile), else the
   desktop app, else a new tab.

Then wait until the app has loaded (WhatsApp shows a loading screen for several seconds). A login screen is
an error that says so.

## Opening a chat

The open chat is named by its message box, and that is the only proof used:

| App | Box name | Search |
|---|---|---|
| WhatsApp | `Type a message to Sam Lee` / `Type a message to group Book Club` | the search box; results are `grid "Search results."` |
| Discord | `Message @Sam` / `Message #general` / `Message Group Name` | Ctrl+K: `combobox "Quick Switcher"`, options have refs |

- If the box already names the wanted chat, nothing is searched.
- WhatsApp results come in sections (`Chats`, `Contacts`, `Groups in common`, `Messages`): only chats and
  contacts count. A result row is `row` > `gridcell` > `gridcell "Sam Lee 9:41 PM"`. Enter in the search box
  opens the first result; any other is clicked by its ref (needs the abu change below). With text in it the
  search box has no accessible name: it is the textbox above the `All` filter.
- Discord options read `Sam, Sammy, sam123` (a person) or `general, Text Channels, Book Club` (a channel:
  name, category, server). Type `@name` for people, `#name` for channels.
- Names: exact first, then the nickname in brackets (`Samuel (Sam)`), then all said words. Two chats equally
  good means ask. A near miss (speech-to-text) is only suggested, never opened.
- After opening, the box's name must be that of the chosen chat, else it fails.

## Sending

`chat_send` goes through `_gate({safety.SEND})` exactly as `browser_type(submit=True)` does: at Auto the
judge may allow it (it sees the box name), otherwise Auren asks "Send “hello” to Sam on Discord?" with the
chat already on screen. The send itself is abu's `input.type` with `submit` and
`expect = {url, name: <box name>}`, so a chat switch refuses it. Unsent text already in the box is never
overwritten silently. Afterwards the box must be empty.

## abu changes

1. A tab-order wrapper (`focusable`) no longer swallows the rows and clickable items inside it. WhatsApp
   wraps its whole chat list in one, so chat rows had no ref and a click on a name hit the list.
2. `observe: false` on `input.click`, `input.type`, `input.press`: no snapshot after the action, for a caller
   that reads for itself.

## Checked on the real apps (2026-12-11)

Through Auren's own brain, with abu from `chat-apps`: a send to the user's own WhatsApp chat 5.5 s from the
request to the reply, to a Discord DM 5 s, to a channel of a named server 9 s (search, judge and send included);
an already open chat is proven in under a second, a search adds about 3.5 s (four page reads at about 0.85 s).
Asked at the default level and at Auto, nothing sent to the wrong chat, an unsent draft, a made-up name and a near
miss were all refused. Formats it found that the first version didn't know: switcher people are
`Name, User, username[ , N unread message(s)]`, Discord servers are `clickable "N mention(s), Name"` with folders
as `treeitem`, and abu's link lines end in `→ "address"`.

## Order of work

1. Fix: after a spoken yes the brain ran the same approval again and said it had expired.
2. abu changes.
3. `hands/chat.py`, `chat_open`, `chat_send`, prompt, status labels, web app launcher flags.
4. Review, then a live check on the real apps (read-only unless the user allows test messages).

## Known limits

- Two WhatsApp chats with an identical display name can't be told apart by the message box, so a send into an already open one trusts the box name.
- A draft typed in the few milliseconds between the final check and the type is overwritten.
- Web app launchers that put flags before the address (`--app=`) lose them.
- A Discord group chat whose name contains ", Bot, " or ", User, " or ends in ", N unread messages" can rank like a person of that name; the composer check then refuses the send (safe, but the user is asked to open it).
- Server and DM names holding words like "unread" or "(direct message)" can mislead the read-only listing, never a send: a send is proven by the message box.
- A non-own chat whose name holds me, myself, yourself or self is never described to the judge as the user's own, so at Auto it asks the user.
- The Discord DM list (names and usernames) is only read when Discord is on the direct-messages page.
- Making room for a narrow WhatsApp window moves the whole window: for an ordinary tab, the user's browser window with all its tabs.
- Discord's direct-message list only draws the chats in view: of two same-named contacts, one far down the list isn't seen, and the one in view is taken (the question names the username).
