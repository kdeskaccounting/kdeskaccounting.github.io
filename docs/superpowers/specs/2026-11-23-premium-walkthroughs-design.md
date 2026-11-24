# Premium product walkthroughs — design (2026-11-23)

Status: for Stephen's approval (builder check done).

## Why

Prospective buyers watch the product walkthroughs on the Gumroad listings and the
kdeskaccounting.com product pages. Stephen may also share them on LinkedIn. The eight current
walkthroughs have the right scope but poor execution:
- the stock voice (Kokoro) sounds robotic;
- the pan-and-zoom over still screenshots moves in visible steps, not smoothly;
- the ASC 842 one still shows v1.3, not v2.1.

The remake keeps what each video covers and changes how it looks and sounds, so it feels like a
founder showing you his product.

Success: Stephen is happy to post any of them on LinkedIn under his name. Motion is smooth at
every moment. The voice sounds like him. Each action lands on the word that describes it. Every
number spoken or shown matches the file a buyer downloads.

## What gets made

Eight walkthroughs, one per product with a video today:
- ASC 842 Lease Accounting Workbook
- ASC 606 workbook
- ASC 340-40 commission kit (`asc606-kit`)
- Fixed assets
- Month-end close
- Runway
- SaaS metrics
- RSU planner

The existing specs are in `marketing/video/<slug>/scenes.yaml`. The current long-form cuts run
about 3 to 5.5 minutes, and the new ones should be similar.

**Order.** ASC 842 comes first and goes to Stephen for review. The other seven are not built
until he approves it. Lessons from his review apply to all of them.

## The look (Stephen chose option B)

![Option B still](assets/2026-11-23-walkthrough-frame-b.png)

This still is the approved composition: window size and position, caption plate bottom-centre,
photo bubble bottom-left. The photo here is a placeholder, so his picture is not committed to
this public repo.

- **Frame.** 1920×1080. Real Excel's window, including its title bar showing the workbook name,
  floats on the KDesk navy background: a radial gradient from #24406A to #0E1B2E. The window has
  rounded corners and a soft, deep shadow.
- **Camera.** The camera eases in toward the region being discussed (the cell being typed or the
  block of results) and eases back out to the whole window between sections. All motion is
  continuous: sub-pixel interpolation, eased curves, and no integer-pixel stepping.
  - The old stair-stepping came from ffmpeg `zoompan` truncating to whole input pixels. The fix
    must not depend on that filter.
  - Record at Retina resolution so a zoomed shot stays sharp.
- **Cursor.** The cursor glides with easing. It never teleports. It clicks or selects the cells
  being talked about, and typing appears character by character at a human pace.
- **Stephen's photo.** A circular bubble bottom-left, Loom-style. It has a thin white ring and a
  shadow, at roughly 9% of frame height. The source is his LinkedIn profile picture
  (`~/Downloads/Linkedin Profile Picture.jpeg`; copy it once to `~/kdesk-analytics/private/` and
  read it from there, outside the repo). It is a still, not a webcam.
- **Captions.** One short key-point caption per beat, such as "One rate drives every lease". It
  sits bottom-centre on a dark plate in the site's type: IBM Plex Sans, with the site's tokens.
  Each caption appears on the word it summarises. These are not word-by-word karaoke captions.
  - Separately, write an `.srt` of the full narration for YouTube and LinkedIn.
- **Open and close.**
  - Open: a short title card in the site brand, with the logo C monogram and wordmark. Use the
    SVGs in `static/images/brand/`.
  - Close: a card with the product name, the price and the product URL.
  - No more than about 3 seconds each.
- **Sound.**
  - Stephen's voice.
  - A quiet music bed that is sidechain-ducked under the voice.
  - Loudness normalised to −16 LUFS integrated, −1.5 dBTP. Reuse the `audio:` mix chain already
    in `scripts/video/make_short.py`.
  - No whooshes. This is a walkthrough, not a Short.

## How it's made (Stephen's decisions)

- **Real Excel on screen.** Microsoft Excel for Mac is installed on this Mac. The video is a real
  screen recording of Excel, driven by a script: mouse moves, clicks, typing, tab switches,
  scrolling.
  - It is not an HTML copy of the sheet, which is what the old pipeline rendered.
  - Stephen accepts that the Mac is unavailable while a video records, about 5 to 10 minutes
    each.
  - Do not record while another Claude session is driving the Mac. Check before each recording
    run and wait if one is.
- **Voice.** ElevenLabs professional voice clone "Stephen – Park Detective", on the same
  ElevenLabs account and key the pipeline already uses (`~/kdesk-analytics/elevenlabs-api-key.txt`).
  Look the voice up by name. Stephen approved using it for KDesk.
  - Narrate through the existing `scripts/video/narrate.py` path with `--require-provider
    elevenlabs`. It writes `scene_NN.words.json` word timings.
  - Run `--dry-run` for the character and credit estimate before the first paid synthesis.
  - Synthesis is billed, and the cache avoids paying twice. Don't tune by re-synthesising.
  - **Credits (Stephen: "we'll find out").** Go ahead on the current plan. If ElevenLabs
    refuses for quota (HTTP 401 `quota_exceeded`, or 402), stop and tell Stephen how many
    characters are left to narrate. Never buy credits or change the plan, and never fall back
    to another voice.
- **Actions keyed to words.** The script says what happens on which word, for example: "on
  'rate', select Setup!C11 and type 5.25". The recorder follows that timeline, and the edit
  re-times sections onto their words (see review item 2). So
  the narration is synthesised first and the recording follows its timeline.
- **Scripts.** Start from each spec's existing narration and tighten it into how Stephen talks:
  plain, first person where natural, no hype.
  - Stephen approves every script before synthesis.
  - ASC 842 needs a real rewrite for v2.1:
    - eight working tabs plus Instructions;
    - the Payment Schedule tab;
    - escalations and free rent;
    - start- or end-of-month timing;
    - the weighted-average disclosures on Rollforward.
- **Source files.** Each video opens a fresh copy of the current shipped paid file, the same file
  Gumroad serves.
  - Copy it to a temp directory first. Never open or save any original, whether in
    `~/kdeskaccountingtemplates/` or the main checkout's `dist/templates/`.
  - Close it without saving.
  - Show the file's own sample data. Any input typed on camera must make the workbook do
    something true and visible.

## Calls made after the builder check (Claude's, for Stephen to check)

- **A separate walkthrough spec.** Each video gets its own `marketing/video/<slug>/walkthrough.yaml`,
  holding the narration, the action timeline, the source file and the captions. The existing
  `scenes.yaml` files are left alone, so the Shorts, covers and old posters don't change.
- **Stephen reviews the script with its actions inline.** He reads one document per video. Each
  beat shows its narration with the actions marked on their trigger words, like
  `[on "rate": select Setup!C11, type 5.25]`. That way he approves what will be typed as well as
  what will be said.
- **Excel's interface.**
  - The ribbon is collapsed to tabs only, which leaves more room for cells.
  - The account name, avatar and Share button are masked in post with a flat patch in the
    title-bar colour. Stephen doesn't have to sign out.
  - The window title shows only the workbook name.
- **Recording sessions are booked, not unattended.** Stephen says "go" when the Mac is free.
  The run keeps the Mac awake with `caffeinate` for its own duration only. No system settings
  are changed, and auto-lock and sleep return to normal when it exits.

## Required by review (Fable, 2026-11-23)

1. **Proof gate first.** Before any script work or paid synthesis, produce a silent 15-second
   clip of scripted real Excel, with the ribbon and status bar as they will really appear,
   composited onto the backdrop with one camera move in and out. Stephen signs it off. The
   still above is a simplified mock-up of Excel, and the proof clip settles the real look.
2. **One global timeline, and a defined sync.**
   - Build a single timeline for the whole video from the per-scene WAV durations and
     `words.json`. Those files are per scene and include each scene's lead-in.
   - An action *starts* on its trigger word's start time.
   - Tolerance is ±3 frames at the output rate.
   - Excel's latency varies, so the recorder logs the actual time of every event. The edit then
     re-times each section of the recording to land on its word. Live waits are not trusted.
3. **Capture.**
   - Capture at 60 fps and deliver 1920×1080 at 30 fps.
   - Use window-level capture through ScreenCaptureKit, not ffmpeg avfoundation, which records
     the whole display.
   - Window capture drops pop-ups such as dropdown lists. The action timeline must not depend on
     one, or the builder must capture that moment differently and say how.
   - Pin Excel's zoom level, window size and light appearance in every run.
4. **Freeze numbers before synthesis.**
   - A silent rehearsal in real Excel performs every typed input and reads back the results.
   - The script Stephen approves quotes those read-back values.
   - Nothing is synthesised until the numbers are frozen.
5. **Pronunciation test.**
   - Before the full narration, synthesise one short paid line containing "ASC 842",
     "340-40", "IBR" and a dollar amount, for Stephen's ear.
   - Compare the account's remaining quota with the `--dry-run` total first, where the API
     allows it.
6. **Voice id never in git.**
   - Resolve the voice's id from its name at runtime.
   - Pass it to `narrate.py` (for example `--voice`, or an untracked override file).
   - Never write it into tracked YAML.
7. **Exact source file per product.**
   - Pin each video to an exact source file. Not everything is in `~/kdeskaccountingtemplates/`:
     fixed assets and month-end close live in the main checkout's untracked `dist/templates/`.
   - The ASC 340-40 kit's current spec points at the ASC 606 v9 workbook. Find the right file.
   - Verify each file against the copy Gumroad serves before recording.
8. **Input safety and full-frame privacy.**
   - Before every click or keystroke, confirm Excel is frontmost and the target window is the
     expected workbook. Abort on any focus loss.
   - Provide a kill switch (a hotkey, or a file whose presence stops the run).
   - Apply the account mask in window coordinates, before the camera transform.
   - Scan every frame for unmasked UI, not only the frames at action times.

**Not adopted, for Stephen to raise if he wants them.** Fable also suggested:
- a spoken hook before the title card;
- a cut of 90 seconds or less for LinkedIn.

Both change the scope Stephen said was right, so they're left out. The music bed must be
sourced and its `bed.lufs` measured, because the repo has none yet.

## Constraints

- **Copy rules.** Never call Stephen a CPA, imply CPA services, or say "audit-ready". Make no
  promise about audit outcomes. Educational tone, no tax advice. Prices are never spoken. They appear only on the end card,
  checked against the live Gumroad price on render day, so a price change means re-rendering a
  card and not re-narrating.
- **Screen hygiene.** Nothing personal or unrelated may appear in any frame. That covers the
  desktop, the menu bar, notifications, other windows, recent-file lists and account names.
  - Turn on Do Not Disturb.
  - Capture only the Excel window.
  - Excel must open with no recovery, sign-in or update dialogs. If one appears, the run stops
    rather than recording it.
- **The repository is public.** Commit nothing private: no customer names, addresses, voice
  credentials or file ids. Recordings and build output stay out of git, under
  `scripts/video/build/` as now.
- **Separation.** This lives in the website repo's video pipeline. Don't import from, link to or
  copy files out of `~/kdesk-shorts` or any ParkSheet repo. Lessons from KDesk Shorts are applied
  as ideas.
- **Publishing needs Stephen's OK at each step.** Nothing goes live without his explicit go:
  - **Site:** upload the new mp4s to a new GitHub release and change `video_url` /
    `video_poster` on the product pages. That is a deploy and needs his go.
  - **YouTube:** upload through Chrome only, never `youtube_publish.py` (ledger #71).
  - **Gumroad:** only with his go.
  - **LinkedIn:** he posts himself.
- **Posters.** Regenerate the product-page posters from a frame of the new video in the current
  brand. The old posters are the September design.

## Verification before Stephen sees a video

- Pick a frame at each action's timestamp and confirm it shows the right tab, the selected cell
  and the typed value. Check automatically where possible and look at a contact sheet.
- Measure frame-to-frame camera motion and confirm it has no zero-motion-then-jump steps.
- Every number in the narration and captions appears in the recalculated workbook.
- Confirm loudness and duration with ffprobe and ebur128.

## Left to the builder

- **Mouse and keyboard tooling.** Choose how to drive them: AppleScript or JXA for Excel, and
  Quartz events through pyobjc or `cliclick` (not installed) for the mouse. Recording uses
  ScreenCaptureKit window capture (review item 3).
  - Whether the visible cursor is the real system cursor or one redrawn in post from logged
    positions is the builder's call, as long as it looks smooth.
  - macOS Screen Recording and Accessibility permissions will need Stephen to click Allow once.
    Ask him and don't try to grant them.
- **Compositing tool.** Choose how to composite the window onto the backdrop and drive the
  camera.
- **Sources.** Choose the music bed, from a source licensed for business promotion, never an
  editorial clip. Choose the exact caption wording.
- **Spec format.** Choose the shape of the per-video action timeline, likely an extension of
  `scenes.yaml`.
