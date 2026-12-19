# tv2arr interface

The supplied Overview screenshot sets the appearance of the web app. Use the same navigation, section headings, controls, tables and dialog treatment on all routes. Keep release numbers and catalogue data dynamic.

## Type and color

Use the locally bundled Inter family with Latin and extended Latin characters. Use 800 weight for page titles and metric values, 750 for section headings, and regular weight for table data. Align numeric columns to the right with tabular figures. Use locally bundled Font Awesome Free glyphs for icons.

Use the variables in `tv2arr/static/app.css`. The dark page background is `#101113`, the metric strip and panels use `#1c1e20`, and table headings use `#232629`. Lime `#c1fb4e` identifies actions, links and the current page. Pair each success or issue color with a dot and a text label.

## Layout

On desktop, align the header, page title, four connected metrics and activity table to one shared gutter. Highlight the current navigation item with a lime underline. Keep the primary scan action at the right of the page heading. Use square corners, thin horizontal rules and clear whitespace between sections.

On phones, place the main links below the brand and sign-out control. Show metrics in two columns. Each activity row keeps the source or activity name, timestamp and result visible. Tapping the row or activating its timestamp opens the full log. Retain the original table columns on desktop.

## Other screens

Movies and Review queue share a poster grid with the title and metadata directly below each image. Detail and settings pages use flat surfaces with divided rows and rectangular inputs. History reuses the dashboard table styling. Preserve keyboard focus indicators, the native log dialog and reduced-motion behavior.
