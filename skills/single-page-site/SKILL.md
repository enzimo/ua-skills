---
name: single-page-site
description: Builds Universal Agents-styled single-page articles, comparisons, how-tos, and interactive apps with optional structured UI and embedded follow-up chat.
---

# Single-Page Site

## Overview

To turn content that benefits from a browser layout into a hosted local
website, use this skill. Choose the site's information shape before composing
it: `article`, `comparison`, `how_to`, or `app`.

To keep generated pages consistent with Universal Agents, rely on the shared
renderer. Leave `design` unset to keep the default runtime look (frosted
surfaces, Inter/system fonts, ocean-blue controls, and the static polygonal mesh
background, congruent with the main interface), or choose a named look and
structured content components from the shared visual language (`design` +
trusted components) steered to fit the subject and stay congruent with the
overall style. Never supply arbitrary model-authored HTML, CSS, `style`
attributes, or JavaScript.

## Workflow

1. Decide whether a website is warranted.
   Use a site when a durable visual artifact will be easier to scan, compare,
   operate, or revisit than a normal chat response. For short answers, answer
   normally.

2. Choose the site kind from the information shape.
   - Default to `article` for explanations, reports, reference pages,
     collections, and content whose sections can be read independently.
   - Use `comparison` for evaluating alternatives such as products, vehicles,
     services, destinations, or plans.
   - Use `how_to` only when the user explicitly asks for instructions, a
     walkthrough, or a checklist, or when multiple user-executed actions must
     occur in a meaningful order.
   - Use `app` when browser-local interaction, state, or progress is part of
     the value, such as workout trackers, habit boards, practice logs, or goal
     dashboards.
   Do not choose `how_to` merely because the content contains bullets,
   recommendations, a conclusion, or possible next steps. If the main sections
   can be consumed in any order, choose another kind.

3. Clarify only material gaps.
   Ask only questions that change the page's accuracy or utility. For repair,
   electrical, mechanical, legal, medical, financial, or other high-risk
   domains, clarify the user's exact context, constraints, experience, and
   safety boundaries before publishing actionable guidance.

4. Build a structured site spec.
   Use `references/site-spec.md` for supported fields. If `ui/DESIGN.md`
   exists, read it before publishing. Treat UI elements as optional building
   blocks, not required template slots. Include only elements grounded in the
   content and omit empty cards, fake metrics, redundant callouts, and
   decorative controls.

5. Choose the conversation thread.
   For a short, already-focused conversation, keep the current thread by leaving the current `conversation_id` in the site spec. For a long or mixed conversation, first call `create_focused_conversation` with the relevant source turn indexes and a concise summary, then set the returned `conversation_id` in the site spec. This gives the website chat a fresh focused thread without rewriting the original conversation.

6. Publish the site.
   Call `publish_single_page_site(site_spec_json, site_slug, site_kind)` with a JSON object, not prose. Include `conversation_id` when available. Use the selected typed kind rather than encoding the kind only in prose. The tool returns `site_url`, `site_id`, `site_kind`, and the page's path.
   The page is written into `sites/<site_id>/` of the person's folder (`agents/sites/` for work for no person). Do not edit that file to change the page: the host serves it only while it matches what the tool published, so an edited page stops being served. Publish again with `update_site_id` instead; only pages made for the same person can be updated.

7. Reply with the exact URL and important limits.
   Return the exact `site_url`; do not invent or shorten it. Call out unresolved
   assumptions or safety constraints. Mention browser-local state only when the
   page includes checklists, counters, or progress controls. Explain that
   anyone with the link can open the page, and that its embedded chat continues
   the same conversation only for the person it was made for, signed in to
   Web Chat in that browser, while the website host and gateway are running.

## Optional UI Elements

- For `article`, consider content sections, key-point lists, highlight cards,
  callouts, and references.
- For `comparison`, consider option cards, criteria tables, pros and cons,
  best-fit notes, recommendations, and sources.
- For `how_to`, consider prerequisites, materials, tools, safety notes, ordered
  steps, warnings, verification checks, and progress checkboxes.
- For `app`, consider stat cards, counters, progress trackers, task or habit
  checklists, action links, and supporting content sections.
- For every kind (`article`, `comparison`, `how_to`, `app`), you may also include
  an optional `design` object (`style`, `accent`, `cover`, `type`, `layout`) and
  any of the 10 shared visual-language content components (`callout`, `infobox`,
  `figure`, `pullquote`, `stats`, `cards`, `steps`, `timeline`, `comparison`,
  `checklist`) inside `sections` (with `"component": "<name>"`) or a top-level
  `components` array. See `references/site-spec.md` for the allowed names.
- For every kind, include `title`, `summary`, `sections`, and `resources` only
  when they help. Do not force every available element into the page.

## Visual Contract

- Follow `ui/DESIGN.md` when it is available. It is the source of truth for the Universal Agents main interface and the shared visual language used by knowledge page designs and generated sites.
- Rely on `publish_single_page_site` for page chrome, kind-specific layout, shared runtime and visual-language CSS, local bundled fonts (zero external requests), static polygonal background or SVG cover, optional state controls, and embedded chat styling.
- Keep the site spec to structured plain text values and allowed `design` / component names. Do not include raw HTML, scripts, CSS, `style` attributes, Markdown tables, or arbitrary color palettes in `sections` or other fields; unknown design or component names, unknown fields, and unsafe URLs are refused without writing a page.
- Write concise headings, short paragraphs, scannable bullets, compact cards, and clear labels.
- Use safety, warnings, verification fields, and shared content components (`callout`, `infobox`, `stats`, etc.) for structure instead of styling instructions such as "make this red."
- If the user asks for a distinct look, pick an allowed combination from the shared visual language (`design`) steered to fit the subject and stay congruent with the overall style; explain that arbitrary custom CSS, scripts, and raw HTML are not supported for security and legibility.

## Guardrails

Do not publish a site that makes an unsafe request look routine. If the safe
answer is to stop and hire a licensed professional, make that constraint
prominent. Do not invent equipment-specific details, comparison facts, progress
metrics, or user state; ask, research, or state assumptions instead.

For current prices, regulations, model-specific manuals, product recommendations, or other changing facts, verify with current sources before generating the site.
