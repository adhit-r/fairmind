# FairMind website SEO and visitor measurement audit

25 November 2026 · Marketing site at fairmind.xyz

## Why traffic looks low

The live site has a confirmed measurement gap. Fresh desktop and mobile Chrome sessions found a configured PostHog project waiting for consent. Neither the homepage nor the cookie page provided a control to grant it. No requests went to PostHog during those visits. A real visitor could therefore read the site and leave without appearing in that dashboard.

The crawl found no site-wide technical barrier to discovery. Actual Google impressions, indexed pages, historical visitor counts and delivered leads were unavailable. The Netlify connector required reauthentication for observability. A public crawl cannot establish search demand, rankings or traffic loss.

## Audit findings and changes

| Area | Production evidence | Action |
| --- | --- | --- |
| Crawl and indexing signals | All 31 URLs in the sitemap returned 200 on the submitted URL. Each had an indexable robots directive, self-canonical, one H1, unique title and unique description. HTTP and www reached the HTTPS apex. A missing route returned 404. | Keep the sitemap. Verify Google’s selected canonical and actual index status for the homepage, features, EU AI Act, ISO 42001 and NIST AI RMF guides in Search Console. |
| Internal discovery | The local built site linked to 27 pages in one click from home and the other three in two. No broken internal page links or fragments surfaced. Docs, sign-in and blog opened in Chrome. Historical blog slugs share a catch-all redirect to the research hub. | Export old landing URLs with clicks or external links. Give each relevant URL a direct redirect to its surviving article once matched. |
| Search intent | The live homepage H1 begins “Governance that runs itself.” Use cases and research also lead with slogans. Titles already identify the subject. | Updated all three H1s locally to identify AI governance workflows, use cases and research. Prominent text now renders before animation JavaScript runs. |
| Guide credibility | The catalogue lists 51 frameworks, standards and risk lists. Fifteen have a dedicated guide. Seven guides lacked the template’s primary-source section. | Added official publisher links locally for the EU AI Act, GDPR, NIST AI RMF and ISO 42001. Next, source the DPDP, NITI Aayog and RBI FREE-AI guides, verify time-sensitive claims, and record the actual reviewer and review date. |
| Original evidence | Each of the four research cards leads to a broader product page. A reader following the fairness methodology card reaches the release gate. | Publish one worked gate decision showing the input data, group sizes, metric, threshold, uncertainty, verdict and retest. Link the research card and a relevant blog article to the example. |
| Mobile and performance | Five representative pages fit 390 px and 1440 px viewports. The two homepage visualizations eagerly import a shared 548 KB Three.js bundle (about 134 KB compressed). The public PageSpeed API returned a quota error. | Use Search Console’s mobile Core Web Vitals if field data exists. Profile mobile startup, then test delaying both visualizations. Transfer size alone cannot establish a failed Core Web Vital. |
| Structured data | Chrome parsed Organization, WebSite, SoftwareApplication and FAQPage on home. A representative framework guide also included breadcrumbs and TechArticle. | Keep the existing schema. Prioritize guide content and provenance ahead of additional markup. |
| Brand and referrals | Public search also surfaced other businesses called Fairmind. The OECD catalogue has a listing for this project. | Review the listing’s links and description. Use a consistent FairMind by Axonome attribution and link directly between relevant blog articles, guides and examples. |

Public evidence includes the [robots file](https://fairmind.xyz/robots.txt), [sitemap](https://fairmind.xyz/sitemap-0.xml), [framework catalogue](https://fairmind.xyz/frameworks/), [research hub](https://fairmind.xyz/research/) and [OECD listing](https://oecd.ai/en/catalogue/tools/adhit-rfairmind).

## Visitor information and conversions

The local implementation reuses the marketing site’s existing PostHog project. When its public key and regional host are configured, a visitor gets equally accessible allow and decline buttons. The footer reopens settings. A versioned, first-party cookie remembers either choice for up to 180 days. Global Privacy Control and supported Do Not Track signals keep tracking off. Deployments using a separate consent manager can set PUBLIC_CONSENT_MODE=external and supply the existing consent callback. The privacy, cookie and retention pages describe these choices.

Use the following dashboard definitions after release. Website visit counts cover consenting, measurable browsers. Browser identifiers can change when a visitor clears storage or uses another device.

| Question | Source and measurement |
| --- | --- |
| Is Google showing FairMind? | Search Console Performance. Compare the last 28 days with the preceding 28 days by landing page, query, country and device. Separate branded queries from framework and evaluation queries. |
| Where do visitors arrive? | PostHog. Count unique anonymous visitors and sessions with website_page_loaded. Break down by first landing path, referring domain, device and available campaign attribution. Filter site_area to marketing. |
| Which pages generate interest? | Build an ordered session funnel from website_page_loaded to website_link_clicked with destination_path equal to /request-access/, then website_form_started and website_form_submitted with form_path equal to /request-access/. Report direct arrivals at the form separately. |
| How many requests reached FairMind? | Count accepted access requests in Formspree separately from contact inquiries. Both forms use the same endpoint. A browser submit event is an attempt and can precede a network failure. Reconcile weekly totals without sending names, messages or emails to analytics. |
| Who wants a reply? | Use the contact details a person deliberately submits to FairMind. The marketing-site analytics integration does not identify an anonymous visitor by name or employer. |

## Verification and rollout

The production-shaped Astro build generated 32 pages including the 404 page. Local Chrome tests used a test project key and intercepted the analytics network. At 390 and 1440 px they checked no collection before choice or after decline, outbound requests after allow, consent across navigation, withdrawal, storage cleanup and persistence after reload. A browser advertising Global Privacy Control kept capture inactive. These tests establish browser behavior. Production receipt, retention settings, and private account dashboards still need verification.

1. Release the site through the normal production workflow, preserving the existing FairMind PostHog project and regional host. Confirm the built-in controls appear on the public domain. In a consenting test browser, open a framework guide and follow Request access. Verify website_page_loaded and the CTA event in the correct PostHog project. Withdraw in the footer and verify capture stops.
2. In the verified Search Console domain property, submit the sitemap index. Record the baseline before interpreting changes. Review exclusions and the Google-selected canonical for the five URLs above. Inspect the performance report by hostname or page prefix when separating the marketing site from the blog and docs. [Google’s Search Console guide](https://developers.google.com/search/docs/monitor-debug/search-console-start/)
3. Test one query cluster first. Start with “ISO 42001 audit evidence” and the existing ISO guide. Add a worked example and a contextual link from the most relevant blog article. Record the release date and compare that page’s impressions, clicks, consenting visits and access requests over the next complete 28-day window.
4. Use the observed bottleneck to choose the next investment. Indexed pages with few impressions warrant a review of demand, intent and distribution. Impressions with weak clicks warrant a query-by-query review of position, title and snippet. Visits with few CTA clicks warrant a review of the example and offer. Submit attempts with few accepted leads warrant a form-delivery check. [Google’s traffic diagnosis guide](https://developers.google.com/search/docs/monitor-debug/debugging-search-traffic-drops)

## Production release verification

The fixes went live on fairmind.xyz on 25 November 2026. Roadmap and Changelog now appear in the desktop header and mobile menu. The homepage, both destination pages, robots file and sitemap returned HTTP 200. The release includes an explicit standard PostHog pageview after opt-in for the Web Analytics dashboard.

At 01:46:37 IST on 25 November, a production Chrome visit to /changelog/ selected Allow analytics. PostHog US returned HTTP 200 with status Ok for the standard $pageview event carrying the fairmind.xyz hostname and /changelog/ path. Ingestion receipt was verified directly. The private dashboard requires project sign-in.

View traffic in the FairMind project's Web Analytics dashboard. Select the fairmind.xyz hostname to exclude the separate Netlify preview test. Visitors, Views and Sessions appear at the top, acquisition is under Channels and Referrers, and Top paths shows the pages visited. [PostHog Web Analytics](https://app.posthog.com/web)

[Netlify production deployment](https://app.netlify.com/projects/fairmind-website-t41tz/deploys/6b05f08b5addbedbc0ab0b1f) · [Source pull request](https://github.com/adhit-r/fairmind/pull/563)
