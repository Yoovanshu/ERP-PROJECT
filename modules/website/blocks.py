"""Content blocks editors can stack on a page in the website editor (/cms/)."""
from wagtail import blocks
from wagtail.documents.blocks import DocumentChooserBlock
from wagtail.images.blocks import ImageChooserBlock
from wagtail.snippets.blocks import SnippetChooserBlock

TONE_CHOICES = [("sky", "Sky"), ("bougainvillea", "Bougainvillea"), ("marigold", "Marigold"), ("neem", "Neem"), ("lilac", "Lilac")]


class CalloutBlock(blocks.StructBlock):
    tone = blocks.ChoiceBlock(choices=TONE_CHOICES, default="sky")
    title = blocks.CharBlock(required=False)
    text = blocks.RichTextBlock(features=["bold", "italic", "link"])

    class Meta:
        icon = "warning"
        template = "website/blocks/callout.html"


class ButtonBlock(blocks.StructBlock):
    label = blocks.CharBlock()
    url = blocks.URLBlock(required=False)
    page = blocks.PageChooserBlock(required=False)
    document = DocumentChooserBlock(required=False)
    primary = blocks.BooleanBlock(required=False, default=True)

    class Meta:
        icon = "link"
        template = "website/blocks/button.html"


class QuoteBlock(blocks.StructBlock):
    quote = blocks.TextBlock()
    person = blocks.CharBlock(required=False)
    role = blocks.CharBlock(required=False)

    class Meta:
        icon = "openquote"
        template = "website/blocks/quote.html"


class ImageBlock(blocks.StructBlock):
    image = ImageChooserBlock()
    caption = blocks.CharBlock(required=False)
    alt = blocks.CharBlock(help_text="Describe the picture for people who cannot see it.")

    class Meta:
        icon = "image"
        template = "website/blocks/image.html"

    def get_context(self, value, parent_context=None):
        from . import media_services

        context = super().get_context(value, parent_context)
        context["picture"] = media_services.body_image_view(value.get("image"), value.get("alt"))
        return context


class VideoBlock(blocks.StructBlock):
    """A video chosen from Videos (an uploaded file or a YouTube or Vimeo link). A video that is missing, or whose file is gone, shows nothing to visitors."""

    video = SnippetChooserBlock("website.VideoClip", help_text="Choose a video from Videos. To add one first, open Snippets, then Videos, then Add video. Only publish pictures of people who have agreed.")

    class Meta:
        icon = "media"
        label = "Video"
        template = "website/blocks/video.html"

    def get_context(self, value, parent_context=None):
        from . import media_services

        context = super().get_context(value, parent_context)
        context["video"] = media_services.video_view(value.get("video"))
        return context


class GalleryPhotoBlock(blocks.StructBlock):
    image = ImageChooserBlock()
    alt = blocks.CharBlock(max_length=160, help_text="One sentence saying what the photo shows, for people who cannot see it. Required.")
    caption = blocks.CharBlock(required=False, max_length=200, help_text="Optional. Shown under the photo and in the large view.")


class GalleryBlock(blocks.StructBlock):
    """Up to 24 photos in the order given, each with required alt text and an optional caption. A photo opens large in a viewer that works with a keyboard and a phone."""

    title = blocks.CharBlock(required=False, max_length=80, help_text="Optional heading above the photos.")
    photos = blocks.ListBlock(GalleryPhotoBlock(), min_num=1, max_num=24, label="Photos, in the order shown",
                              help_text="Only publish pictures of people who have agreed. If you are unsure, ask the data protection contact first.")

    class Meta:
        icon = "image"
        label = "Photo gallery"
        template = "website/blocks/gallery.html"

    def get_context(self, value, parent_context=None):
        from . import media_services

        context = super().get_context(value, parent_context)
        context["gallery"] = media_services.gallery_from_block(value)
        return context


class FactsBlock(blocks.StructBlock):
    """A row of short facts, e.g. "2 years" / "Duration"."""

    items = blocks.ListBlock(blocks.StructBlock([("value", blocks.CharBlock()), ("label", blocks.CharBlock())]))

    class Meta:
        icon = "list-ul"
        template = "website/blocks/facts.html"


class LinksBlock(blocks.StructBlock):
    title = blocks.CharBlock(required=False)
    links = blocks.ListBlock(blocks.StructBlock([
        ("label", blocks.CharBlock()),
        ("url", blocks.URLBlock(required=False)),
        ("document", DocumentChooserBlock(required=False)),
        ("note", blocks.CharBlock(required=False)),
    ]))

    class Meta:
        icon = "doc-full"
        template = "website/blocks/links.html"


class BodyBlock(blocks.StreamBlock):
    heading = blocks.CharBlock(form_classname="title", icon="title", template="website/blocks/heading.html")
    text = blocks.RichTextBlock(features=["h3", "bold", "italic", "link", "ol", "ul", "document-link"])
    callout = CalloutBlock()
    quote = QuoteBlock()
    image = ImageBlock()
    video = VideoBlock()
    gallery = GalleryBlock()
    facts = FactsBlock()
    links = LinksBlock()
    button = ButtonBlock()
    table = blocks.StructBlock(
        [("caption", blocks.CharBlock(required=False)), ("rows", blocks.ListBlock(blocks.ListBlock(blocks.CharBlock(required=False))))],
        icon="table", template="website/blocks/table.html",
    )


class LedgerLineBlock(blocks.StructBlock):
    label = blocks.CharBlock()
    value = blocks.IntegerBlock()
    suffix = blocks.CharBlock(required=False, default="+")
