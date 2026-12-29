# Running SetupLabs as a website

The hosted version is the same app with accounts. Each user has their own files and results, and nobody
else can see them. It runs on [Fly.io](https://fly.io), and GitHub puts it there, so you install nothing.

## Put it online

1. **Fly.io.** Create an account and add a card. In the dashboard, open Tokens and create an
   organization token.
2. **An email account to send from.** People get a link by email to join or to choose a new password.
   Your users see this address, so consider a separate Gmail account. Turn on 2-Step Verification, then
   create an app password at <https://myaccount.google.com/apppasswords>.
3. **GitHub.** In this repository, open Settings, then Secrets and variables, then Actions, and add
   four repository secrets:

   | Secret | Value |
   | --- | --- |
   | `FLY_API_TOKEN` | The token from step 1 |
   | `MAIL_USER` | The address from step 2 |
   | `MAIL_PASSWORD` | The app password, not the account's normal one |
   | `ADMIN_EMAIL` | The address you will sign in with yourself |

4. **Start it.** Open Actions, then deploy, then Run workflow. Pick a name and a region near your users.
   The site is then at `https://NAME.fly.dev`. If the name is taken, pick another.
5. **Join your own site** with the `ADMIN_EMAIL` address. Your Account screen then also lists the users,
   and lets you remove them.

To put a newer version online, run the workflow again with the same name.

## Limits

These are in `fly.toml`: 50 users, 3 GB for each, and a disk that grows from 5 GB to at most 50 GB.
When the disk is full, uploads are refused. One analysis runs at a time and the others wait. Emails stop
at 300 a day.

The site sleeps when nobody is using it, so the first visitor waits a moment.

## Good to know

- Fly.io copies the disk every day and keeps the copies for 5 days. Its
  [guide](https://docs.fly.io/volumes/snapshots) says how to bring one back.
- `flyctl logs` or the dashboard shows errors. They never include passwords or links.
- Keep it to one machine. The accounts and the queue of analyses live on that machine's disk and in its
  memory.
- Each file is read in a process of its own, with a time limit, so a damaged or hostile file can't stop
  the site.
- The privacy page is in `setuplabs/web/account.js`. Read it before you invite people, and change it if
  you change what is stored.
- To send from another email service, also set `MAIL_HOST` and `MAIL_FROM` as Fly.io secrets. Port 587 is
  used.
