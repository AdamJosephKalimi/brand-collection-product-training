"""
Vision Analysis Service

Analyzes PDF pages using GPT-4o vision to extract descriptions of visual content.
Used for context documents (lookbooks, mood boards) that are image-heavy.
"""

import os
import base64
import asyncio
import logging
from typing import List, Dict, Any, Optional
from io import BytesIO

import fitz  # PyMuPDF
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class VisionAnalysisService:
    """Service for analyzing PDF pages using vision models."""

    # Default image settings
    DEFAULT_DPI = 150  # Balance between quality and token cost
    MAX_IMAGE_WIDTH = 1024  # Resize to reduce tokens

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

    def render_pdf_page_to_base64(
        self,
        pdf_bytes: bytes,
        page_num: int,
        dpi: int = None
    ) -> Optional[str]:
        """
        Render a PDF page to a base64-encoded PNG image.

        Args:
            pdf_bytes: Raw PDF file bytes
            page_num: Page number (0-indexed)
            dpi: Resolution for rendering (default: 150)

        Returns:
            Base64-encoded PNG string, or None if failed
        """
        dpi = dpi or self.DEFAULT_DPI

        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")

            if page_num >= len(doc):
                logger.warning(f"Page {page_num} out of range (doc has {len(doc)} pages)")
                doc.close()
                return None

            page = doc[page_num]

            # Render at specified DPI
            zoom = dpi / 72  # 72 is default PDF DPI
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat)

            # Resize if too wide (reduces token cost)
            if pix.width > self.MAX_IMAGE_WIDTH:
                scale = self.MAX_IMAGE_WIDTH / pix.width
                new_width = int(pix.width * scale)
                new_height = int(pix.height * scale)
                # Re-render at scaled size
                zoom = (dpi / 72) * scale
                mat = fitz.Matrix(zoom, zoom)
                pix = page.get_pixmap(matrix=mat)

            # Convert to PNG bytes
            png_bytes = pix.tobytes("png")

            doc.close()

            # Encode to base64
            return base64.b64encode(png_bytes).decode("utf-8")

        except Exception as e:
            logger.error(f"Failed to render PDF page {page_num}: {e}")
            return None

    async def analyze_page_image(
        self,
        image_base64: str,
        page_num: int,
        custom_prompt: str = None
    ) -> Dict[str, Any]:
        """
        Analyze a page image using GPT-4o vision.

        Args:
            image_base64: Base64-encoded PNG image
            page_num: Page number for reference
            custom_prompt: Optional custom prompt (default: PAGE_ANALYSIS_PROMPT)

        Returns:
            Dictionary with page number and analysis
        """
        prompt = custom_prompt or self.PAGE_ANALYSIS_PROMPT

        try:
            response = self.client.chat.completions.create(
                model=self.VISION_MODEL,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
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

            summary = response.choices[0].message.content.strip()

            logger.info(f"Analyzed page {page_num + 1}: {len(summary)} chars")

            return {
                "page": page_num + 1,  # 1-indexed for display
                "summary": summary
            }

        except Exception as e:
            logger.error(f"Failed to analyze page {page_num}: {e}")
            return {
                "page": page_num + 1,
                "summary": f"[Analysis failed: {str(e)}]",
                "error": True
            }

    async def process_context_document(
        self,
        pdf_bytes: bytes,
        max_pages: int = 50,
        parallel_limit: int = 5
    ) -> Dict[str, Any]:
        """
        Process a context document PDF, analyzing each page with vision.

        Args:
            pdf_bytes: Raw PDF file bytes
            max_pages: Maximum pages to process (default: 50)
            parallel_limit: Max concurrent API calls (default: 5)

        Returns:
            Dictionary with page summaries and combined summary
        """
        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            page_count = min(len(doc), max_pages)
            doc.close()

            logger.info(f"Processing context document: {page_count} pages")

            # Render all pages to base64 first
            page_images = []
            for i in range(page_count):
                img_b64 = self.render_pdf_page_to_base64(pdf_bytes, i)
                if img_b64:
                    page_images.append((i, img_b64))
                else:
                    logger.warning(f"Skipping page {i} - render failed")

            # Process pages in parallel batches
            page_summaries = []

            for batch_start in range(0, len(page_images), parallel_limit):
                batch = page_images[batch_start:batch_start + parallel_limit]

                # Create tasks for this batch
                tasks = [
                    self.analyze_page_image(img_b64, page_num)
                    for page_num, img_b64 in batch
                ]

                # Run batch in parallel
                batch_results = await asyncio.gather(*tasks)
                page_summaries.extend(batch_results)

                logger.info(f"Processed pages {batch_start + 1}-{batch_start + len(batch)} of {len(page_images)}")

            # Sort by page number
            page_summaries.sort(key=lambda x: x["page"])

            # Create combined summary for RAG
            combined_parts = []
            for ps in page_summaries:
                if not ps.get("error"):
                    combined_parts.append(f"[Page {ps['page']}]\n{ps['summary']}")

            combined_summary = "\n\n".join(combined_parts)

            logger.info(f"Context document processed: {len(page_summaries)} pages, {len(combined_summary)} chars total")

            return {
                "page_count": page_count,
                "vision_summaries": page_summaries,
                "combined_summary": combined_summary
            }

        except Exception as e:
            logger.error(f"Failed to process context document: {e}")
            raise


# Global service instance
vision_analysis_service = VisionAnalysisService()
