# Store listing: Chrome Web Store and Microsoft Edge Add-ons

Text and files for submitting the FairMind browser extension as an unlisted (Chrome) or hidden (Edge) item. The
publisher is Adhithya Rajasekaran as an individual.

| File | What it is for |
| --- | --- |
| `dist/fairmind-browser-extension.zip` | The package to upload to both stores. `npm run pack` writes it. |
| `icons/128.png` | Chrome store icon (128x128) |
| `store/logo-300.png` | Edge store logo (300x300) |
| `store/screenshot-banner.png` | Screenshot 1 (1280x800): the optional banner on a stand-in AI page |
| `store/screenshot-popup.png` | Screenshot 2 (1280x800): the toolbar popup for the stand-in organisation "Acme" |

`npm run store` writes the zip, checks that it loads in Edge and does nothing without managed settings, and makes the
screenshots and the logo. The AI pages in the screenshots are stand-ins; no real account is used.

## Name

FairMind

## Short description

Installed by your organisation: checks whether AI sites use a company account. Never reads prompts, cookies or other sites.

(This is the manifest's description, 123 characters. Chrome shows it as the summary; Edge has no separate field.)

## Detailed description

FairMind for Chrome and Edge is for organisations that use FairMind to govern AI. An organisation installs it on its
managed browsers with its device management (Google Admin, Intune, Jamf or Group Policy), together with its own
settings. It does nothing on a browser where no organisation has installed those settings.

What it does:
- On a short list of AI websites (ChatGPT, Claude, Gemini, Perplexity, Microsoft Copilot and DeepSeek), it checks
  whether the person is signed in with a company account or another one.
- The account's address is compared with the company's email domains inside the browser. Only the answer leaves the
  browser: company account, other account or unknown.
- For ChatGPT and Claude it also checks whether the workspace is the organisation's. For Microsoft Copilot and
  DeepSeek it notes only that the site was opened.
- It sends each site's answer to the organisation's FairMind at most once a day.
- If the organisation turns it on, a short note at the top of the page asks the person to sign in with their company
  account. It never blocks anything.

What it never does:
- Read prompts, replies or anything typed in a chat
- Read cookies, passwords or sign-in tokens
- Run on any other website or read browsing history
- Send the address of a personal account

The toolbar button shows each person what it checks, today's answer per site and what was sent.

How to set it up: https://docs.fairmind.xyz/docs/journeys/shadow-ai-laptops (step 6)
Privacy: https://docs.fairmind.xyz/docs/reference/browser-extension-privacy

## Category

- Chrome: Productivity, then Workflow & Planning
- Edge: Productivity

## Single purpose

Tells an organisation, which installed the extension with its device management, whether its people are signed in
to a short list of AI websites with a company account or another one.

## Permission justifications

| Permission | Why it is needed |
| --- | --- |
| `storage` | Reads the settings the organisation installs through device management (`chrome.storage.managed`, schema in `schema.json`), and keeps today's answer per site so each site is sent at most once a day and the popup can show it (`chrome.storage.local`). |
| `identity` | Reads the browser profile's account (`chrome.identity.getProfileUserInfo`) to name the person when the organisation's settings do not name them. |
| `identity.email` | `getProfileUserInfo` returns the profile's email address only with this permission. It is used only when the settings hold no `person`, and only the company address is sent. |
| Host access (content scripts on chatgpt.com, chat.openai.com, claude.ai, gemini.google.com, perplexity.ai, www.perplexity.ai, copilot.microsoft.com, copilot.com, chat.deepseek.com) | The content script reads which account is signed in on these AI sites only (from the page, or from the site's own account endpoint on the same origin) and shows the optional banner. There are no other host permissions. |
| Remote code | None. All code is in the package. |

## Data use disclosures

Chrome Web Store, Privacy practices tab:

- **Personally identifiable information: yes.** The person's company email address, as named by the organisation's
  device management settings, the browser profile or a company account seen on one of the listed AI sites. It is sent
  to the organisation's FairMind with each answer. The email address of a signed-in AI account is read and compared in
  the browser; a personal address is never sent.
- **Web history: yes, limited.** Which of the listed AI sites were opened that day, with the answer for each. No other
  site and no page addresses.
- Health, financial and payment, authentication, personal communications, location, user activity and website
  content: no.
- Certify all three: the data is not sold or transferred to third parties outside the approved use cases, not used or
  transferred for purposes unrelated to the single purpose, and not used or transferred to determine creditworthiness
  or for lending.
- Privacy policy URL: https://docs.fairmind.xyz/docs/reference/browser-extension-privacy

Edge Add-ons: the same privacy policy URL in **Properties**, and "Yes" to the question whether the extension
accesses, collects or transmits personal information.

What is collected, in one place: per listed AI site, whether the signed-in account is a company one (work, personal
or unknown, and why), and the person named by the organisation's device management. Not sold. Not used for anything
else.

## Notes for reviewers

Paste into Edge's **Notes for certification** and, if asked, Chrome's review contact:

> This extension is for organisations and works only when installed by device management with managed settings
> (`storage.managed_schema` = `schema.json`). Installed without settings, it does nothing: the toolbar popup says "Not
> set up" and no site is read. To see it work, set these values as the extension's managed policy (Windows registry
> `HKLM\Software\Policies\Microsoft\Edge\3rdparty\extensions\<extension ID>\policy`, or the Chrome equivalent):
> `url` and `token` from a FairMind test organisation, `domains` = ["acme.example"], `banner` = true. Then open
> claude.ai signed in with any account outside that domain: the banner appears, and the popup shows "Other account".

The `url` and `token` must come from a FairMind test organisation you create for review, never a customer's.

## Submission checklist

1. Bump `version` in `manifest.json` for every new upload (stores reject a version they already have), then run
   `npm install` once and `npm run store` in `apps/browser-extension`. All checks print `ok`.
2. **Chrome Web Store**
   - Sign up at https://chrome.google.com/webstore/devconsole with a Google account as an individual. There is a
     one-time registration fee (US$5 when this was written; the dashboard shows the current amount). Turn on 2-Step
     Verification, which the store requires to publish.
   - In **Account**, set the publisher name and contact email, and answer the trader declaration. As an individual
     not trading, choose non-trader; this is your decision.
   - **Add new item** and upload `dist/fairmind-browser-extension.zip`.
   - **Store listing**: the detailed description, category and language from this file; `icons/128.png` as the icon;
     both screenshots. The small promo tile (440x280) is optional.
   - **Privacy practices**: the single purpose, each permission justification, remote code "No", the data use
     disclosures and the privacy policy URL.
   - **Distribution**: visibility **Unlisted**, all regions. Then **Submit for review**.
   - After it is published, the item ID (32 letters) is in the dashboard and at the end of the store URL.
3. **Microsoft Edge Add-ons**
   - Register at https://partner.microsoft.com/dashboard/microsoftedge/ with a Microsoft account, as an **Individual**
     account. There is no registration fee.
   - **Create new extension** and upload the same zip.
   - **Availability**: visibility **Hidden**, all markets.
   - **Properties**: category, privacy policy URL, website https://docs.fairmind.xyz/docs/journeys/shadow-ai-laptops,
     support contact adhi.r@axonome.xyz.
   - **Store listings** (English): the detailed description, `store/logo-300.png` as the logo, both screenshots.
   - Paste the reviewer notes into **Notes for certification**, then **Publish**.
   - After it is published, the extension ID is on the extension's **Overview** page and in its store URL. It differs
     from the Chrome ID.
4. Put both IDs into the guide, `apps/docs/content/docs/journeys/shadow-ai-laptops.mdx` step 6: the
   `ExtensionInstallForcelist` entries and the `<extension ID>` in the macOS preference domains and Windows registry
   paths (Chrome's ID for Chrome, Edge's for Edge). Then remove "the browser extension is not yet in the Chrome Web
   Store or Edge Add-ons" from the Early access note.
