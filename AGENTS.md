# Repository Guidelines

## Project Structure

`arbio_mock_ui.html` is the interactive reference for Arbio’s guest reservation screens. Its `<style>` block contains the design tokens and embedded fonts. Elements marked with `data-view` define screens, and inline JavaScript handles navigation and forms. Images are embedded in the HTML.

`prompt1.txt` records the hackathon notes. Follow its light-theme direction when building new UI. The dataset, team assignments, and implementation sequence are in [the project plan](plan.md).

## Local Development

Run `xdg-open ./arbio_mock_ui.html` from the repository root, or open the file directly in a browser. The mock runs without a build step. Use the **Screens** menu to jump to a page or switch the reservation between **Before** and **During** stay states.

## Coding Style and Naming

Use tabs for nested markup, CSS declarations, and JavaScript blocks in the mock. Reuse tokens such as `--ark-brand` and `--ark-radius-card`. Follow the existing camelCase function names and kebab-case view identifiers. When changing navigation, keep targets such as `data-go="report-issue"` aligned with the corresponding `data-view`.

## Testing

Verification for the mock is manual. The checkout has no configured test runner or coverage target. Exercise changes at widths below and above the 640px breakpoint. For example, open **Report an issue**, select a category, choose **Continue**, and use **Back** to verify that the category stays selected.

## Commits and Pull Requests

Git history is unavailable in this checkout. As a default, use a short imperative subject such as `Fix issue category selection`. In a pull request, describe the affected screen, list the checks performed, and link a related issue when available. Include screenshots for visual changes. Keep local `.env` values out of commits and screenshots.
