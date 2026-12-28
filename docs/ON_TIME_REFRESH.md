# Starting the daily refresh on time

GitHub can start scheduled jobs hours late. A small Cloudflare Worker (`workers/start-refresh/`) starts the same job at 15:45 Oman time, Sunday to Thursday. At 16:00 it looks again and starts the job only if none is running or finished. GitHub's own schedule stays as a backup.

The Worker has no public address. It can only start this repository's jobs. It holds no prices or site files.

## Set it up once (owner only)

**1. Create the GitHub token.** Open https://github.com/settings/personal-access-tokens/new and choose:
- Token name: `start-msx-refresh`
- Expiration: up to one year. Put a reminder in your calendar a week before.
- Repository access: **Only select repositories**, then `oman-stock-intelligence`
- Repository permissions: **Actions: Read and write**. Leave everything else as it is (Metadata: Read-only is added by itself).

Keep the page open until step 3. Never put the token in a file, a commit or a chat.

**2. Put the Worker on Cloudflare.** In a terminal, from the project folder:

    cd workers/start-refresh
    npx wrangler@4.177.0 deploy

Answer `y` if it asks to install Wrangler, Cloudflare's own tool. Sign in to Cloudflare in the browser window that opens.

**3. Store the token.** In the same folder:

    npx wrangler@4.177.0 secret put GITHUB_TOKEN

Paste the token when it asks. It is not shown while you paste.

## Check it

- After 15:45 on the next trading day, https://github.com/rajeshkamal3321/oman-stock-intelligence/actions shows a "Daily MSX Price Refresh & Deploy" run started by `workflow_dispatch`.
- In Cloudflare: Workers & Pages > `start-msx-refresh` > Settings > Trigger Events > View events. A new schedule can take 15 minutes to become active.

## If it stops

The site then falls back to GitHub's late schedule. The event log in Cloudflare gives the reason:
- `GitHub answered 401`: the token expired or is wrong. Create a new one and repeat step 3.
- `GitHub answered 403` or `404`: the token lacks the repository or the Actions permission.
- `The secret GITHUB_TOKEN is missing`: repeat step 3.

To remove it: `npx wrangler@4.177.0 delete` in the same folder, then delete the token on GitHub.
