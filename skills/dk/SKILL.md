---
name: dk
description: Explain something as a DK page, the illustrated-reference style of Dorling Kindersley books — a real object photographed on plain white, with short labels, annotations and captions around it, so the picture carries the explanation. Makes one HTML page that prints to PDF. Triggered by `/dk`, and when the user asks for a DK answer, reply, response, page or spread, or says to explain, show or give something "as a DK" or "DK style". Use it even when the request names no subject, as in "give me that as a DK", since the skill works out what "that" is.
argument-hint: "[what to explain; bare for what this conversation was about]"
---

# DK page

One page that explains one thing with a picture. The picture carries the
explanation and the text supports it.

## The method

- **One spread, one idea.** The page is a self-contained unit, opened by a
  headline and a standfirst, with smaller related images around one central
  picture. A larger subject takes as many spreads as it needs, down one page or
  over several.
- **Readers start anywhere.** The page has several ways in, and is read in any
  order.
- **The picture comes first.** Choose the object before writing a word, and
  write only what the picture cannot say. A text with illustrations found for
  it afterwards is the opposite of this method.
- **Objects look real.** Cut out on white, with a drop shadow, at actual size
  where that is possible. White takes away every other association, so the
  thing itself holds the attention. An exploded view, a cross-section or a
  close-up shows what the outside hides.
- **Text comes in layers**, read in this order, and each makes sense without
  the others:

  | Layer | What it does | Such as |
  |---|---|---|
  | Label | names a part, in bold | **Tail** |
  | Annotation | adds one detail to its label, in italics | *one on each hindwing* |
  | Caption | explains one picture, under a short bold heading | **Blue band** runs down both pairs of wings. |
  | Introduction | the standfirst: why the subject matters | a few sentences |

  Each is as short as the picture lets it be, and no length is set.

- **Design, not decoration.** The form follows what the subject needs: a
  machine is taken apart, a process runs left to right, a comparison sits side
  by side at one scale. The template is a start, never a formula. Nothing is
  on the page only to look good.

The first five are how DK's own people and *Eye* magazine describe its books.

## Steps

1. **Name the idea** in one sentence, and the object that shows it. With no
   subject named, it is what the conversation was last about; in a
   conversation with none, ask. For
   something with no body, such as software, a rule or a plan, use the real
   thing people touch, or draw the thing as parts that can be pointed at. When
   neither would explain it better than a paragraph, say so and stop.
2. **Check the facts.** Every label states something true, and is verified as
   any claim is. A part that cannot be identified for certain is not labelled.
3. **Get the picture.**
   - `commons_photo.py search "<two or three words>" --to <scratchpad folder>`
     finds free photos; every word must match, so fewer words find more. Look
     at the previews, and prefer a plain background, even light and the whole
     object in frame.
   - The search words go to Wikimedia: for private or work subjects, search
     only for the everyday object, never for a name.
   - `commons_photo.py fetch` saves the chosen one and prints its credit, which
     goes in the page's credits line with what was changed, such as
     "background removed".
   - Cut it out with ImageMagick into a transparent WebP: flood-fill from the
     corners, then trim. Look at the edges.
   - When no photo fits, draw the object as inline SVG, solid and lit from one
     side, never as an icon.
4. **Build the page** from `template.html` beside this file, as
   `<folder>/<slug>/index.html` with its images next to it. The folder is
   `project_file.sh --value dk_site` where the project has one, and `~/dks`
   where it has none, which stays private. In a `dk_site` folder, add the page
   to the folder's index.
   - The look is the user's own: `brand.css` sets the title, fonts, colours,
     both themes and the footer, and `picture.css` beside the pages adds only
     the spread and its labelled picture. A page's own `<style>` holds
     nothing but its drawing, in brand's variables. A rule every page needs goes in
     `picture.css`.
   - Both stylesheets live in the hub clone, `~/src/oceanhue/iguigova.github.io`.
     A page in `~/dks` links them, `brand.js` and `picture.js` there by whole
     path, and drops the `analytics.js` line and the footer's links.
   - `--ratio` on the stage is its width over its height. Set it, and the
     object's size, before placing any label. The object is what the eye
     goes to first, and it gets there by the white space round it, not by
     filling the page.
   - Every position is a percentage of the stage. Place the object, read each
     part's point off the render, and set the label's `data-at` to it.
   - Labels sit in the white space all round the object, near the parts they
     name, so no leader crosses another or runs over text. A label's class says
     which side of the picture it is on, and `--x --y` is where its line
     leaves it.
   - A stage holds any number of objects, and a page any number of stages, so a
     sequence, a comparison or a thing taken apart gets a `section` with a stage
     of its own.
   - Real text everywhere, `alt` on every image, and nothing in colour alone.
5. **Look at it.** `page_shots.sh <page> <scratchpad folder>` renders the page
   wide, on a phone and printed, and says how many sheets it takes; any
   number is fine.
   Open all three images. Each leader touches the part its label names, no
   text overlaps, and the picture is the first thing seen. Fix and look again.
6. **Test it without the text.** Read only the labels, then only the captions:
   each pass alone tells something true and whole. Cut what repeats. Pass the
   text through the `voice` skill.
7. **Open it** for the user with `xdg-open` and give its path. Say that its
   button prints it or saves it as a PDF.
8. **Publish only on a yes.** A `dk_site` folder is public once pushed. Ask,
   naming the page, before committing and pushing it, and never offer it for a
   page holding work, private or personal information.

The page never carries DK's name, logo or cover design as its own branding,
nor a photo or scan from a DK book.
