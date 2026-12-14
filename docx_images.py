"""Ordinary DOCX conversion without disposable image payloads.

MarkItDown 0.1.5 asks Mammoth for base64 images, then truncates those data
URIs during HTML conversion. Emit only the URI header at the Mammoth boundary
instead. Placement and alt text still belong to Mammoth; Markdown rendering,
styles and math preprocessing still belong to the pinned MarkItDown backend.
This adapter is intentionally not an image extraction implementation.
"""

import mammoth
from markitdown.converter_utils.docx.pre_process import pre_process_docx
from markitdown.converters._docx_converter import DocxConverter


@mammoth.images.img_element
def _image_reference(image):
    # Opening without reading preserves missing/disabled external image errors.
    # No per-occurrence image bytes, decoding, base64, or asset cache is needed:
    # ordinary Markdown retains only this MIME header, even for distinct assets.
    with image.open():
        pass
    return {"src": f"data:{image.content_type};base64,"}


class OrdinaryDocxConverter(DocxConverter):
    def convert(self, file_stream, stream_info, **kwargs):
        if kwargs.get("keep_data_uris"):
            raise ValueError("Ordinary DOCX conversion cannot retain image payloads")
        # Explicitly close MarkItDown's private preprocessed ZIP on all paths.
        with pre_process_docx(file_stream) as prepared:
            html = mammoth.convert_to_html(
                prepared,
                style_map=kwargs.get("style_map"),
                convert_image=_image_reference,
            ).value
        return self._html_converter.convert_string(html, **kwargs)
