# Focus Lock and phone features: copy

The voice for every user-facing line of docs/plans/focus-and-phone.md (drafted with Gemini). Where two
options are given, use the first one, except the attempt counter: use Option B. Contractions are fine
("can't", "you're"). Keep `{slots}`; pluralise `{minute_word}` properly.

## 1. Start Sheet

- **Title:** `Focus Lock`
- **Subtitle:** `Lock distracting apps and windows until you finish.`
- **Reason field label:** `What are you working on`
- **Reason field placeholder:** `Finish the DBMS assignment`
- **Quick-pick labels (25 / 60 / 90 min):**
  - **Option A:** `25 min · Sprint` / `60 min · Deep` / `90 min · Block`
  - **Option B:** `25 min · Short` / `60 min · Steady` / `90 min · Long`
- **Custom label:** `Custom (25+ min, 5-min steps)`
- **App picker title:** `Apps to lock`
- **"Never locked" note:** `Phone, Messages, Maps, authenticators, banking apps, and Settings stay open.`
- **Projection line:** `Finish this session: +{grace_earned} grace {minute_word}`
- **Start button:** `Start Focus Lock`
- **Undo toast (10s countdown):** `Focus Lock started. {seconds}s to undo.` · Action: `Undo`

---

## 2. Lock Overlay (Blocked Phone App)

- **Headline (≤40 chars):**
  - **Option A:** `{app} is locked for now.`
  - **Option B:** `Stay with your focus.`
- **Reason line:** `You set this time to {reason}.`
- **Time-left line:** `{remaining} left in this session`
- **Bank line:** `Grace bank: {bank} min available`
- **Grace stepper label:** `Unlock for (1–5 min)`
- **"Use N minutes" button:** `Use {n} {minute_word}`
- **"Not now" button:** `Not now`
- **Emergency call button:** `Emergency call`
- **Attempt counter line:**
  - **Option A:** `{ordinal} try this session.`
  - **Option B:** `{ordinal} try on {app} this session.`
- **No-grace-left state:** `No grace minutes left. {app} unlocks when the session ends.`

---

## 3. Grace Running

- **Ongoing notification:**
  - **Title:** `{app} unlocked for {remaining}`
  - **Body:** `Locks again when grace ends.`
- **30-seconds-left warning:** `30 seconds of grace left. {app} locks again soon.`
- **Re-lock moment:** `Grace ended. {app} is locked again.`

---

## 4. Session End

- **Completion notification:**
  - **Title:** `Focus Lock complete`
  - **Body:** `{duration} min finished. +{earned} grace {minute_word} added to your bank.`
- **Spoken line (≤20 words):** `Session complete. You finished {duration} minutes and earned {earned} grace minutes. Your apps are open.`
- **Earned-grace line:** `+{earned} grace {minute_word} credited. Bank: {bank} min.`
- **Tamper / abandoned line:** `Focus Lock ended because accessibility access was turned off. No grace minutes were added.`

---

## 5. Desktop Overlay (Hyprland Laptop)

One line shorter than the phone lock overlay by combining reason and time remaining into one line and omitting the emergency call action.

- **Headline (≤40 chars):** `{window} is locked for now.`
- **Reason + time-left line:** `{remaining} left · {reason}`
- **Bank line:** `Grace bank: {bank} min available`
- **Grace stepper label:** `Unlock window for (1–5 min)`
- **"Use N minutes" button:** `Use {n} {minute_word}`
- **"Not now" button:** `Not now`
- **Attempt counter line:** `{ordinal} try this session.`
- **No-grace-left state:** `No grace minutes left. {window} unlocks when the session ends.`

---

## 6. Spoken Lines (Stop Early & Grace Left)

- **Asked to stop early (≤20 words):**
  - **Option A:** `I cannot end a session early. {remaining} minutes remain, or you can use grace for a moment.`
  - **Option B:** `No early exits on Focus Lock. Use a few grace minutes if something truly cannot wait.`
- **Asked how much grace is left:**
  - **Idle:** `You have {bank} grace minutes in your bank.`
  - **In session:** `You have {bank} grace minutes in your bank, with {projected} more if you finish this session.`

---

## 7. Study Session

- **Start line:** `Study session started. Tell me what you are covering whenever you are ready.`
- **Break check-in:** `You have been at this for {elapsed} minutes. Want a short break, or keep going?`
- **End recap prompt:** `Good work. Before we close out, what did you learn in this session?`
- **Saved-note confirmation:** `Saved to your study notes under {topic}.`

---

## 8. "Where Did I Leave Off"

- **Spoken summary template (≤35 words):** `You left off in {app_or_project} on {file_or_task}, {time_ago}. Next up was {next_step}.`

---

## 9. Alerts While Away (Phone Notifications)

Title ≤30 characters; body ≤80 characters.

- **Agent finished**
  - **Title:** `Agent finished`
  - **Body:** `{task_summary} finished on {device}.`
- **Approval needed**
  - **Title:** `Approval needed`
  - **Body:** `{actor} asks to {action}. Fingerprint required.`
  - **Actions:** `Approve` · `Deny`
- **Reminder due**
  - **Title:** `Reminder due`
  - **Body:** `{reminder_text} · {time}`
- **Long command finished**
  - **Title:** `Command finished`
  - **Body:** `{command} exited {code} after {duration}.`

---

## 10. Find My Phone

- **Ringing notification:**
  - **Title:** `Finding your phone`
  - **Body:** `Auren is ringing this device from {pc_name}.`
  - **Button:** `Stop ringing`
- **Spoken confirmation on PC:** `Ringing your phone now. Tap Stop ringing on the screen when you find it.`

---

## 11. What Did I Miss

- **Spoken summary template:** `While you were away, you got {count} notifications: {highlights}. Want me to reply to any of them?`
- **Empty state:** `Nothing new came in while you were away.`
- **Reply confirmation:** `Sent to {recipient}: {message}.`
- **"Can't reply to this one" line:** `I cannot reply to that one from here. Open {app} on your phone to answer.`

---

## 12. Phone Control and Mirror Setup Checklist

- **(a) Accessibility "Phone control":** `Turn on Phone control in Accessibility so Auren can lock apps and tap on screen.`
- **(b) Notification access:** `Allow notification access so Auren can read incoming alerts and send replies.`
- **(c) Android 13+ "Allow restricted settings":** `Open App info for Auren, tap the top-right menu, and choose Allow restricted settings.`
- **(d) Wireless debugging pairing for the mirror:** `Turn on Wireless debugging in Developer options and enter the pairing code to mirror your screen.`
