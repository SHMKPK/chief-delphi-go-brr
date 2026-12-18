# Chief Delphi → Slack thread mirror

Mirrors FRC build threads from [Chief Delphi](https://www.chiefdelphi.com) into Slack.
Each matching topic becomes one parent message in Slack, and every post in it becomes a threaded
reply. A GitHub Actions workflow runs the sync every 15 minutes, so new posts show up as new replies.

- **RI3D** topics go to `#ri3d-threads`
- **BUILD** (Open Alliance / build thread / build blog) topics go to `#build-threads`

All matching rules live in [`config.yaml`](config.yaml).

---

## Setup

### 1. The GitHub repository

This project lives at <https://github.com/SHMKPK/chief-delphi-go-brr>, a public repository.
To run your own copy, fork it or push these files to a new repository's default branch.

> **Public or private?** GitHub Actions is free and unlimited on public repositories. A private
> repository on the Free plan gets 2,000 Actions minutes a month. This workflow runs 96 times a day
> and each run is billed as at least 1 minute (usually 1–2), so it uses roughly 3,000–6,000
> minutes a month. For a private repo, either pay for minutes or change the cron in
> `.github/workflows/sync.yml` to something like `*/30 * * * *`.

`user_agent` in `config.yaml` points at this repository, because Chief Delphi asks automated
clients to identify themselves. If you run a copy, change it to your own repository URL.

### 2. Create the Slack app

1. Go to <https://api.slack.com/apps> and click **Create New App** → **From scratch**.
2. Name it (for example `Chief Delphi Mirror`), pick your workspace, and click **Create App**.
3. In the left sidebar, open **OAuth & Permissions**.
4. Under **Scopes** → **Bot Token Scopes**, click **Add an OAuth Scope** and add:
   - `chat:write`: post and update messages
   - `chat:write.public`: post in public channels the bot hasn't joined
5. Scroll back up and click **Install to Workspace**, then **Allow**.
6. Copy the **Bot User OAuth Token**. It starts with `xoxb-`. Treat it like a password.

### 3. Create the channels and invite the bot

1. In Slack, create `#ri3d-threads` and `#build-threads` if they don't exist.
2. In each channel, send:
   ```
   /invite @Chief Delphi Mirror
   ```
   (use the name you gave the app). The bot has to be invited to private channels.
   `chat:write.public` covers public channels, but inviting it there too does no harm.
3. Get each channel's ID: click the channel name at the top to open its details. The **Channel ID**
   is at the bottom of the **About** tab and looks like `C0123456789`.

### 4. Add the GitHub secrets

In your repository, go to **Settings** → **Secrets and variables** → **Actions** and click
**New repository secret** three times:

| Name               | Value                              |
| ------------------ | ---------------------------------- |
| `SLACK_BOT_TOKEN`  | the `xoxb-…` token from step 2     |
| `BUILD_CHANNEL_ID` | the ID of `#build-threads`         |
| `RI3D_CHANNEL_ID`  | the ID of `#ri3d-threads`          |

Also check **Settings** → **Actions** → **General** → **Workflow permissions**. The workflow asks for
`contents: write` so it can commit `state.json`. If your organization limits the default token to
read-only, or branch protection blocks pushes to the default branch, the commit step will fail.

### 5. Do a dry run first

A dry run prints every Slack message it would send. It posts nothing and never writes `state.json`.
It still stops at the 300-message cap, so you see exactly what the first real run would do.

**On GitHub:** go to **Actions** → **Sync Chief Delphi to Slack** → **Run workflow**, tick
**dry_run**, and click **Run workflow**. Open the run's log to read the messages.

**Or locally** (Python 3.12):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m cd_slack_mirror --dry-run
```

No Slack token or channel IDs are needed for a dry run. Add `--max-messages 20` for a shorter
preview.

### 6. Go live

Run the workflow once more with **dry_run** unticked, or wait for the next 15-minute slot.
The first runs backfill every existing post of every matching topic, oldest first, at most
300 messages per run. A large backfill (with today's rules, about 400 posts) can take a couple of runs
to catch up. After that, each run only posts what is new.

---

## How it works

1. **Discovery.** Collects candidate topics from both category listings, the four tag listings,
   and an `in:title` search for each phrase. It pages through each source until topics are older
   than `cutoff_date`, then deduplicates by topic ID. Category IDs are looked up from
   `/categories.json` on every run (RI3D is currently 79, FRC Open Alliance is 89).
2. **Matching** (`cd_slack_mirror/matching.py`):
   - RI3D if the category, a tag, or the title matches the RI3D rules. Otherwise BUILD if the
     BUILD rules match. RI3D wins when both match.
   - Year filter: include if `2027` appears as a whole word in the title or tags ("2026-2027"
     counts). Otherwise exclude if 2015–2026 appears. Otherwise include only if the topic was
     created on or after `cutoff_date` **and** its title contains "build thread", "build blog",
     "RI3D" or "robot in 3 days" (`no_year_title_patterns`). This drops general discussions,
     like laptop advice in the Open Alliance category. Years count as whole words only, so
     `frc2022` or team `12027` are not read as years.
   - FTC threads are excluded: anything in the FTC Open Alliance or FIRST Tech Challenge
     categories, tagged `ftc`, or with "FTC" in the title. A thread whose title also says "FRC"
     is kept, such as a combined "FRC 12062 & FTC 32539" thread. See the `exclude:` block in
     `config.yaml`.
   - BUILD topics must name a team (`require_team: true`): a number in the title that isn't a
     year, such as "FRC 1710" or "2102", or an `frcNNNN` tag. This drops discussions *about*
     build threads. RI3D topics are exempt, since RI3D groups usually aren't numbered teams.
   - Titles matching `^About the .* category$` are skipped.
3. **Mirroring.** Topics already in `state.json` go first, then new topics oldest first. A new
   topic gets a parent message, then every post as a threaded reply. After new replies, the parent
   is updated with `chat.update` to show the post count and latest activity. Small-action posts
   (such as "topic closed") are skipped. Edits and deletions are ignored.
   Each reply shows up to `max_images_per_post` of the post's pictures (default 4) as Slack image
   blocks, with a "+N more images on Chief Delphi" note if there are more. Video previews, emoji
   and quoted posts' images are left out. If Slack can't load an image, or it's a type Slack
   can't display (such as .webp), it's posted as an "Image" link instead.
4. **State.** `state.json` maps `topic_id → {channel, thread_ts, last_post_number}`. It is saved
   after every reply and every topic, so an interrupted run resumes where it stopped. The workflow
   commits it back to the repo at the end of every run, including failed ones.

**Limits:** at most one Slack call every 1.1 s, with `Retry-After` honored on HTTP 429. About one
Chief Delphi request per second with a descriptive User-Agent. At most 300 `chat.postMessage`
calls per run (parent updates via `chat.update` are throttled but not counted). All of these are
in `config.yaml`.

**Team:** taken from an `frcNNNN` tag if there is one. Otherwise it's the first number in the title
that isn't a year from 2015–2027 (and not the "3" in "Robot in 3 Days"). If nothing is found it
shows "—".

## Common tasks

- **Change the rules:** edit `config.yaml` and push. Matching is re-checked on every run, but
  topics already being mirrored keep being followed, even if an edit means they no longer match.
- **Stop mirroring a topic:** remove its entry from `state.json`. Unless you also change the rules,
  it will be picked up again as new on the next run. To stop it for good, add a
  `skip_title_patterns` entry for it.
- **Re-mirror everything:** delete the Slack messages and reset `state.json` to `{}`.
- **Run the tests:** `pip install -r requirements-dev.txt && pytest`

## Testing updates with one active thread

To check that new Chief Delphi posts show up as new Slack replies, mirror one busy thread into a
test channel. Run this from your local copy, using the test channel's ID for both channels:

```bash
SLACK_BOT_TOKEN=xoxb-... BUILD_CHANNEL_ID=C_TEST_ID RI3D_CHANNEL_ID=C_TEST_ID \
  python -m cd_slack_mirror --topic https://www.chiefdelphi.com/t/some-thread/12345 --recent 3
```

- `--topic` mirrors only that thread, skipping discovery and the matching rules. A thread that
  doesn't match the rules goes to the BUILD channel. Repeat `--topic` for several threads.
- `--recent 3` posts only the thread's last 3 posts the first time instead of its whole history.
  `--recent 0` posts just the parent message and then waits for new posts.

After someone posts on Chief Delphi, run the **same command** again. Only the new post should
appear as a reply, and the parent's post count and latest activity should update.

When you're done, reset the local progress file so these test threads aren't carried forward:
`git checkout state.json`. Don't commit a `state.json` that has test channels in it.

## Exit codes

`0` success · `1` finished, but some topics or discovery sources failed (see the log; progress is
saved) · `2` configuration or fatal Slack error, such as a bad token or the bot not being in the
channel.

## Notes

- GitHub can start scheduled runs several minutes late, and may skip them when Actions is busy.
- GitHub turns off scheduled workflows in a repository with no activity for 60 days. The state
  commits count as activity whenever there are new posts.
