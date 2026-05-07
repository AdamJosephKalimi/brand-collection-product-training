"""
Vision Analysis Service

Analyzes PDF pages using GPT-4o vision to extract descriptions.
Used for image-heavy context documents (lookbooks, mood boards) where
text extraction yields little useful content.

Output is plain text that gets stored in parsed_text and indexed in Pinecone
the same way as text extraction - no special handling needed.
"""

import os
import base64
import asyncio
import logging
from typing import List, Optional

import fitz  # PyMuPDF
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class VisionAnalysisService:
    """Service for analyzing PDF pages using vision models."""

    # Image settings
    DEFAULT_DPI = 150
    MAX_IMAGE_WIDTH = 1024

    # Vision model
    VISION_MODEL = "gpt-4o"

    # Prompt for analyzing fashion lookbook pages
    PAGE_ANALYSIS_PROMPT = """Describe what you see on this page from a fashion brand lookbook or presentation.

Include:
- Visual elements: colors (use specific color names like "dusty rose", "olive green"), textures, fabrics, patterns, garments
- Mood/aesthetic: the feeling or creative direction conveyed
- Any text visible on the page: titles, section headers, descriptions, captions
- Capsule or collection names if present
- Specific details: material names, style references, artistic inspirations

Be specific and detailed. If you see fabric swatches, describe each color. If you see garments, describe the style and materials.
Keep the description concise but comprehensive (150-250 words max)."""

    def __init__(self):
        """Initialize the vision analysis service."""
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("OPENAI_API_KEY not found in environment variables")

        self.client = OpenAI(api_key=api_key)
        logger.info("VisionAnalysisService initialized")

    def _render_page_to_base64(self, pdf_bytes: bytes, page_num: int) -> Optional[str]:
        """Render a PDF page to a base64-encoded PNG image."""
        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")

            if page_num >= len(doc):
                doc.close()
                return None

            page = doc[page_num]

            # Render at DPI
            zoom = self.DEFAULT_DPI / 72
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat)

            # Resize if too wide
            if pix.width > self.MAX_IMAGE_WIDTH:
                scale = self.MAX_IMAGE_WIDTH / pix.width
                zoom = (self.DEFAULT_DPI / 72) * scale
                mat = fitz.Matrix(zoom, zoom)
                pix = page.get_pixmap(matrix=mat)

            png_bytes = pix.tobytes("png")
            doc.close()

            return base64.b64encode(png_bytes).decode("utf-8")

        except Exception as e:
            logger.error(f"Failed to render PDF page {page_num}: {e}")
            return None

    async def _analyze_page(self, image_base64: str, page_num: int) -> str:
        """Analyze a single page image using GPT-4o vision."""
        try:
            response = self.client.chat.completions.create(
                model=self.VISION_MODEL,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": self.PAGE_ANALYSIS_PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/png;base64,{image_base64}",
                                    "detail": "high"
                                }
                            }
                        ]
                    }
                ],
                max_tokens=500,
                temperature=0.3
            )

            return response.choices[0].message.content.strip()

        except Exception as e:
            logger.error(f"Failed to analyze page {page_num}: {e}")
            return f"[Page {page_num + 1}: Analysis failed]"

    async def analyze_pdf(
        self,
        pdf_bytes: bytes,
        max_pages: int = 50,
        parallel_limit: int = 5
    ) -> str:
        """
        Analyze a PDF document using vision, returning combined text descriptions.

        Args:
            pdf_bytes: Raw PDF file bytes
            max_pages: Maximum pages to process
            parallel_limit: Max concurrent API calls

        Returns:
            Combined text description of all pages (same format as text extraction)
        """
        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            page_count = min(len(doc), max_pages)
            doc.close()

            logger.info(f"Analyzing PDF with vision: {page_count} pages")

            # Render all pages to base64
            page_images = []
            for i in range(page_count):
                img_b64 = self._render_page_to_base64(pdf_bytes, i)
                if img_b64:
                    page_images.append((i, img_b64))

            # Process pages in parallel batches
            page_descriptions = []

            for batch_start in range(0, len(page_images), parallel_limit):
                batch = page_images[batch_start:batch_start + parallel_limit]

                tasks = [
                    self._analyze_page(img_b64, page_num)
                    for page_num, img_b64 in batch
                ]

                batch_results = await asyncio.gather(*tasks)

                for (page_num, _), description in zip(batch, batch_results):
                    page_descriptions.append(f"[Page {page_num + 1}]\n{description}")

                logger.info(f"Processed pages {batch_start + 1}-{batch_start + len(batch)} of {len(page_images)}")

            # Combine all descriptions into single text block
            combined_text = "\n\n".join(page_descriptions)

            logger.info(f"Vision analysis complete: {page_count} pages, {len(combined_text)} chars")

            return combined_text

        except Exception as e:
            logger.error(f"Failed to analyze PDF with vision: {e}")
            raise


# Global service instance
vision_analysis_service = VisionAnalysisService()
