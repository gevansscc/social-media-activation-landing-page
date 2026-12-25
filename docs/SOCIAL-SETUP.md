# Hashtag setup for social apps

How to choose the show's hashtag and connect each social app so posts with it reach the moderation queue.

| App | What you need | Lead time | Difficulty |
|---|---|---|---|
| **Bluesky** | Nothing to start; optionally a separate reader account | 0–10 minutes | Easy |
| **Mastodon** | Nothing. Just list which servers to search | 5 minutes | Easy |
| **Instagram** | Business/Creator account, Facebook Page, Meta developer app **approved by Meta** | **Start 4–6 weeks before the show** | Hard |
| On-site upload Wi-Fi | Already built in (README section 6) | — | — |

Nothing reaches the wall on its own. Every post, from every app, waits in **Pending** until a moderator approves it.

### Read-only: GradWall never posts

GradWall only **reads** public posts that carry the hashtag. It never posts, replies, likes, reposts, follows or sends messages on any app, and the program's accounts never appear in anyone's notifications.

- **Mastodon:** no account at all.
- **Bluesky:** no account needed to start. If you do add one, use a separate "reader" account (section 2).
- **Instagram:** Meta only allows hashtag reading through an approved app tied to a Business account, but the app asks for **read permissions only**. Never add publishing or "manage" permissions such as `instagram_content_publish` or `instagram_manage_comments`.

It reads through each app's official search, not by scraping web pages. Scraping Instagram breaks its terms, gets blocked within hours, and can get the account banned. The official routes are already read-only.

---

## 1. Choose the hashtag

Pick it early: it goes on posters, signage and the wall, and Instagram limits how many different tags you can search (see below).

- **Make it unique.** Search it in Instagram, Bluesky and Mastodon first. If strangers already use it, their posts flood your queue. Add the school or year: `#GDGradShow26` rather than `#GradShow`.
- **Letters and numbers only.** No spaces, hyphens or punctuation, because a hyphen ends a hashtag. Underscores work but are easy to miss.
- **Use capital letters for readability on signs.** Matching ignores case, so `#GDGradShow26` and `#gdgradshow26` are the same tag.
- **Keep it short.** Under about 15 characters, so it's easy to type on a phone.
- **Test with a different tag**, e.g. `#GDGradShowTest`, but only one or two, because Instagram counts every tag you search.
- **Lock it in.** Once printed, don't change it.

Set it in **Admin › Settings › Hashtag** (without the `#`). All connected apps switch to the new tag within a minute.

**More than one tag.** If people also use another tag, such as the school's or last year's, list up to 3 more in **Settings › Also search**, separated by commas. Every app then checks each tag, the wall still shows only the main hashtag, and cards in the admin page that came in through an extra tag show it in orange. A post with two of the tags comes in once. Each extra tag is one more search on every check, and on Instagram it counts towards the 30 tags a week, so add them once and leave them.

---

## 2. Bluesky (0–10 minutes)

Photos and videos both come through. Bluesky videos are saved onto the Pi and converted like guests' uploads (README section 6, Videos).

### Option A: no account (try this first)

1. In **Admin › Settings › Where posts come from › Bluesky**, turn **Bluesky** on and leave **Handle** and **App password** blank.
2. **Save settings**. Within a minute, the line under Bluesky should show `✓ … found`.

This uses Bluesky's public search, with no login and nothing tied to the program. Bluesky has restricted anonymous search before, so check the status line a week before the show and again on the day. If it shows ✕, use option B.

### Option B: a dedicated reader account

Bluesky has no read-only app password: any app password could post. GradWall never does, but to keep the program's real account completely out of it, use a separate account that exists only to search.

1. Create a new Bluesky account just for this, e.g. `gdgradwall-reader.bsky.social`. No profile, posts or follows needed.
2. In that account: **Settings › Privacy and security › App passwords › Add App Password**. Name it `GradWall` and leave "Allow access to your direct messages" **off**.
3. Copy the password it shows (format `xxxx-xxxx-xxxx-xxxx`). It's shown only once.
4. In **Admin › Settings › Bluesky**, enter the reader account's **handle** and the **app password**, then **Save settings**.
5. After the show, revoke the app password or delete the reader account.

---

## 3. Mastodon (5 minutes)

No account needed. You choose which Mastodon **servers** to ask for the hashtag. Each server knows about posts from its own members, plus posts from other servers that its members follow.

1. In **Admin › Settings › Where posts come from › Mastodon**, turn **Mastodon** on.
2. **Servers to search**, comma separated. A good start:
   `mastodon.social, mastodon.art`
   Add any server your students or faculty use (check their profile: `@name@server`).
3. **Save settings** and check the status line.

If the status says *"this server only shows hashtag feeds to logged-in users"*, that server requires a login for hashtag feeds. Remove it or try another server. The other servers keep working.

Test a server in your browser first: open `https://mastodon.social/tags/GDGradShow26` (your tag). If you can see posts without logging in, GradWall can too.

---

## 4. Instagram (start 4–6 weeks before the show)

Instagram only allows hashtag search through Meta's official API, and only for apps that Meta has reviewed and approved. Treat it as a bonus: the Bluesky, Mastodon and upload Wi-Fi routes work regardless.

**What to know first**

- The search runs as the program's Instagram **Business or Creator** account.
- Meta must approve your app for the **Instagram Public Content Access** feature and the **instagram_basic** permission. Approval can take days to weeks, and Meta may ask to verify the school as a business.
- **30 different hashtags per 7 days** per account. Every tag you test counts for a week, so test with one or two.
- The API **doesn't say who posted**. Instagram posts show "On Instagram" on the wall; the admin page links to each original.
- **Stories aren't included**, and posts from private accounts can't be found.
- Carousel posts show their first image.

Meta changes these screens often, so if a menu below has moved, look for the same words. Meta's guide: [Hashtag Search](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login/hashtag-search).

### A. Accounts (30 minutes)

1. **Professional account.** In the program's Instagram app: **Settings › Account type and tools › Switch to professional account**. Choose Business or Creator; both work.
2. **Facebook Page.** The program needs a Facebook Page. Create one if it doesn't have one.
3. **Link them.** In Meta Business Suite, or the Page's settings under **Linked accounts › Instagram**, connect the Instagram account to the Page.
4. Make sure the person doing the next steps is an **admin of the Facebook Page**.

### B. Meta developer app (1 hour, then the wait)

5. Go to developers.facebook.com, sign in with that Facebook account, and register as a developer.
6. **Create app**. Choose the options for a **Business** app that uses the **Instagram API with Facebook Login**. Connect it to the program's or school's Business portfolio if asked.
7. In the app's dashboard, add the **Instagram** product (API setup with Facebook Login).
8. Go to **App Review › Permissions and features** and request **only** these read permissions:
   - **Instagram Public Content Access** (feature)
   - **instagram_basic** (permission)
   - **pages_show_list** and **pages_read_engagement**, which are used to find the Instagram account ID

   Don't request anything that publishes or manages: no `instagram_content_publish`, `instagram_manage_*` or `pages_manage_*`. Fewer permissions also makes approval easier.
9. Fill in the review form. Explain the use plainly:
   > "At our graduate exhibition, we display public Instagram posts tagged with our event hashtag on screens in the gallery. The app only reads public hashtag posts; it never posts, comments or interacts with users. Every post is reviewed by a staff moderator before it appears. We don't store or publish data beyond the event."

   Meta usually wants a **screen recording**. Record the admin page showing the Pending queue, approving a post, and the wall showing it. Run GradWall on a laptop with `--seed-demo` to record before Instagram is connected.
10. Complete **Business Verification** if Meta asks (school documents; IT or marketing may already have this).

Until Meta approves, the Instagram status in Settings shows a permissions error. That's expected.

### C. Token and account ID (15 minutes, after approval)

11. Open the **Graph API Explorer** (developers.facebook.com/tools/explorer). Select your app, then **Generate Access Token** with `instagram_basic`, `pages_show_list` and `pages_read_engagement`. Approve the pop-up for the program's Page.
12. **Find the Instagram user ID.** In the Explorer, run:
    `me/accounts?fields=name,instagram_business_account{id,username}`
    Copy the `id` inside `instagram_business_account`. That's the **Instagram user ID** (a long number), not the Page ID.
13. **Make the token last.** Open the **Access Token Debugger** (developers.facebook.com/tools/debug/accesstoken), paste the token, and click **Extend Access Token**. A long-lived token lasts about 60 days. For something permanent, IT can create a *System User* token in Business Settings.
14. In **Admin › Settings › Instagram**:
    - turn **Instagram** on
    - **Instagram user ID**: from step 12
    - **Access token**: the long-lived token from step 13
    - **Graph API version**: the version shown in the Explorer's dropdown (e.g. `v23.0`)
15. **Save settings**. Within a minute the status line should show `✓ … found`.

**Put a reminder in the calendar** to make a fresh token the week of the show (repeat steps 11 and 13).

---

### D. The students' own accounts (optional)

GradWall can also read the students' own Instagram posts by username, with the same user ID and token (Meta's *Business Discovery*), and credit them with the student's @handle. It catches show posts that forgot the hashtag.

- **What each student does:** switch their Instagram to a **Creator** account (Settings › Account type and tools › Switch to professional account › Creator) and keep it **public**. Nothing to install, no sign-in, nothing to approve. Personal and private accounts can't be read.
- **Turn it on** in **Admin › Settings › Students' Instagram accounts**: paste the usernames (one per line; `@` and profile links are fine), set **Posts from** to the start of show week so old portfolio posts stay out (blank: the last 48 hours), and tick **Only posts with the show's hashtag** if you want it stricter. Untick the source to switch it off; the list is kept.
- **Pace:** Meta allows an app about 200 Instagram requests an hour, shared by the hashtag search and the students' accounts. GradWall keeps to about 140: the hashtags take up to 90 an hour (one tag every minute; three tags each every 2 minutes), the students 50 (one account a minute, in turn: with 26 students, each about every half hour). If Meta still says "request limit reached", GradWall leaves Instagram alone for 20 minutes and the status line says so; nothing to do.
- **The status line** lists any account it can't read (misspelled, personal or private), so you know whom to ask.
- Everything waits in Pending. A post found by both the hashtag and a student's account comes in once, with the student's name.
- If the status says the request isn't allowed, your app needs Business Discovery approved too: add it to the App Review request (it uses `instagram_basic` and `pages_read_engagement`).

## 5. Test everything (a week before, and on the day)

1. Set the hashtag to your **test** tag.
2. From a **public** account on each app, post a photo with the test tag.
3. In the admin page, click **Fetch now**. Within about a minute, each test post should appear in **Pending**, and each source in Settings should show a green ✓.
4. Approve one and watch it appear on a screen. Then **Reject** all the test posts.
5. Switch the hashtag to the real one. Check the status lines again on the morning of the show.

---

## 6. Copy for posters and signage

> **Be on the big screen.**
> Post a photo with **#GDGradShow26** on Instagram, Bluesky or Mastodon, or scan the code on the wall to share straight from your phone.
> Your account must be **public**. Stories aren't included. Every post is reviewed before it appears.

---

## 7. Apps that aren't connected, and why

| App | Status |
|---|---|
| **X (Twitter)** | Searching posts needs a paid API plan. Not included. |
| **TikTok** | Hashtag search is only offered to approved researchers. Not available for events. |
| **Facebook** | No public hashtag search in the API. |
| **Threads** | Meta offers a keyword-search API that needs its own app review. It could be added on the same Meta app as Instagram. Ask if you want it. |

People on these apps can still take part through the upload Wi-Fi on site.
