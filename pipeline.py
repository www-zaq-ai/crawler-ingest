#!/usr/bin/env python3
"""
PDF to Clean Markdown Pipeline
Complete workflow: Extract PDF -> Remove duplicate images -> Get descriptions -> Clean markdown
"""

import sys
import argparse
import subprocess
import time
import os
from pathlib import Path
from typing import Optional


class PDFPipeline:
    """Orchestrate the complete PDF processing pipeline"""
    
    def __init__(self, verbose: bool = True):
        self.verbose = verbose
        self.python = sys.executable
        script_dir = Path(__file__).resolve().parent
        self.scripts = {
            'pdf_to_md': str(script_dir / 'pdf_to_md.py'),
            'image_dedup': str(script_dir / 'image_dedup.py'),
            'image_to_text': str(script_dir / 'image_to_text.py'),
            'clean_md': str(script_dir / 'clean_md.py'),
            'inject_descriptions': str(script_dir / 'inject_descriptions.py')
        }
    
    def log(self, message: str):
        """Print log message if verbose"""
        if self.verbose:
            print(message)

    def child_command(self, step: str) -> list[str]:
        if getattr(sys, 'frozen', False):
            return [self.python, step.replace('_', '-')]
        return [self.python, self.scripts[step]]
    
    def run_command(self, cmd: list, step_name: str) -> bool:
        self.log(f"\n--- {step_name} ---")

        start = time.time()
        try:
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
            )
            for line in process.stdout:
                line = line.rstrip()
                if line:
                    print(line)
            process.wait()
            elapsed = time.time() - start
            if process.returncode != 0:
                print(f"✗ {step_name} failed (exit {process.returncode}) [{elapsed:.1f}s]")
                return False
            self.log(f"✓ {step_name} done [{elapsed:.1f}s]")
            return True
        except Exception as e:
            print(f"✗ Error in {step_name}: {e}")
            return False
    
    def process_single_pdf(self, pdf_path: str, output_md: Optional[str] = None,
                          images_dir: str = './images',
                          api_key: Optional[str] = None,
                          api_url: Optional[str] = None,
                          model: Optional[str] = None,
                          threshold: int = 5,
                          format_style: str = 'blockquote',
                          keep_duplicates: bool = False,
                          image_heavy_threshold: int = 30,
                          prompt_mode: str = 'describe') -> bool:
        """
        Process a single PDF through the complete pipeline

        Args:
            pdf_path: Path to PDF file
            output_md: Output markdown path (default: same name as PDF)
            images_dir: Base directory for images
            api_key: API key for image description service
            api_url: Override the image description API base URL
            model: Override the image description model name
            threshold: Image similarity threshold
            format_style: Description format style
            keep_duplicates: Keep duplicate images (don't delete)
            image_heavy_threshold: Word count threshold for image-heavy page classification
            prompt_mode: 'describe' or 'transcribe' — default Pixtral prompt mode

        Returns:
            True if successful
        """
        pdf_path = Path(pdf_path)
        
        if not pdf_path.exists():
            print(f"✗ PDF file not found: {pdf_path}")
            return False
        
        # Determine output paths
        if not output_md:
            output_md = pdf_path.with_suffix('.md')
        else:
            output_md = Path(output_md)
        
        pdf_name = pdf_path.stem
        images_folder = Path(images_dir) / pdf_name
        descriptions_json = images_folder / 'descriptions.json'
        duplicate_mapping = images_folder / 'duplicate_mapping.txt'
        
        self.log(f"\nProcessing: {pdf_path.name} → {output_md}")
        
        # Step 1: Extract PDF with images (page-aware)
        cmd = [
            *self.child_command('pdf_to_md'),
            str(pdf_path), str(output_md),
            '--with-images', '--images-dir', str(images_dir),
            '--image-heavy-threshold', str(image_heavy_threshold)
        ]
        if not self.run_command(cmd, "1. Extract PDF with images"):
            return False
        
        # Check if images were extracted
        if not images_folder.exists() or not list(images_folder.glob('*.png')):
            self.log("\n⚠ No images extracted, skipping image processing steps")
            self.log(f"\n✓ Markdown saved to: {output_md}")
            return True
        
        # Step 2: Remove duplicate images
        cmd = [
            *self.child_command('image_dedup'),
            str(images_folder),
            '--threshold', str(threshold)
        ]
        if not keep_duplicates:
            cmd.append('--delete')
        
        if not self.run_command(cmd, "2. Detect and remove duplicate images"):
            return False
        
        # Check if duplicate mapping exists (only if duplicates were found)
        if not duplicate_mapping.exists():
            self.log("\n⚠ No duplicate mapping found, skipping clean step")
            has_duplicates = False
        else:
            has_duplicates = True
        
        # Step 3: Get image descriptions with Pixtral
        page_classification_file = images_folder / 'page_classification.json'
        cmd = [
            *self.child_command('image_to_text'),
            '--folder', str(images_folder),
            '--output', str(descriptions_json),
            '--prompt-mode', prompt_mode
        ]
        if page_classification_file.exists():
            cmd.extend(['--page-classification', str(page_classification_file)])
        if api_key:
            cmd.extend(['--api-key', api_key])
        if api_url:
            cmd.extend(['--api-url', api_url])
        if model:
            cmd.extend(['--model', model])
        
        if not self.run_command(cmd, "3. Extract text from images (Pixtral)"):
            return False
        
        # Step 4: Clean markdown (remove duplicate image references)
        if has_duplicates:
            cmd = [
                *self.child_command('clean_md'),
                str(output_md),
                '--mapping', str(duplicate_mapping)
            ]
            if not self.run_command(cmd, "4. Clean markdown (remove duplicates)"):
                return False
        else:
            self.log("\n--- 4. Clean markdown (remove duplicates) --- ⚠ skipped (no duplicates)")
        
        # Step 5: Inject image descriptions
        cmd = [
            *self.child_command('inject_descriptions'),
            str(output_md),
            '--descriptions', str(descriptions_json),
            '--format', format_style
        ]
        if not self.run_command(cmd, "5. Inject image descriptions"):
            return False
        
        # Final summary
        self.log(f"\n✓ Done → {output_md}")
        
        return True
    
    def process_folder(self, input_folder: str, output_folder: str,
                      images_dir: str = './images',
                      api_key: Optional[str] = None,
                      api_url: Optional[str] = None,
                      model: Optional[str] = None,
                      threshold: int = 5,
                      format_style: str = 'blockquote',
                      keep_duplicates: bool = False,
                      image_heavy_threshold: int = 30,
                      prompt_mode: str = 'describe') -> dict:
        """
        Process all PDFs in a folder

        Args:
            input_folder: Folder containing PDF files
            output_folder: Folder for output markdown files
            images_dir: Base directory for images
            api_key: API key for image description service
            api_url: Override the image description API base URL
            model: Override the image description model name
            threshold: Image similarity threshold
            format_style: Description format style
            keep_duplicates: Keep duplicate images
            image_heavy_threshold: Word count threshold for image-heavy page classification
            prompt_mode: 'describe' or 'transcribe' — default Pixtral prompt mode

        Returns:
            Dict with processing results
        """
        input_path = Path(input_folder)
        output_path = Path(output_folder)
        
        if not input_path.exists():
            print(f"✗ Input folder not found: {input_folder}")
            return {}
        
        # Find all PDFs
        pdf_files = list(input_path.glob('*.pdf'))
        
        if not pdf_files:
            print(f"✗ No PDF files found in {input_folder}")
            return {}
        
        output_path.mkdir(parents=True, exist_ok=True)
        
        self.log(f"\nFound {len(pdf_files)} PDF file(s)")
        self.log(f"Output folder: {output_path}")
        
        results = {}
        success_count = 0
        
        for idx, pdf_file in enumerate(pdf_files, 1):
            self.log(f"\n[{idx}/{len(pdf_files)}] {pdf_file.name}")
            
            output_md = output_path / pdf_file.with_suffix('.md').name
            
            success = self.process_single_pdf(
                str(pdf_file),
                str(output_md),
                images_dir=images_dir,
                api_key=api_key,
                api_url=api_url,
                model=model,
                threshold=threshold,
                format_style=format_style,
                keep_duplicates=keep_duplicates,
                image_heavy_threshold=image_heavy_threshold,
                prompt_mode=prompt_mode
            )
            
            results[pdf_file.name] = success
            if success:
                success_count += 1
        
        # Final summary
        self.log(f"\nBatch complete: {success_count}/{len(pdf_files)} succeeded")
        
        return results


def main():
    parser = argparse.ArgumentParser(
        description="Complete PDF to Clean Markdown Pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  Single PDF:
    python pipeline.py report.pdf
  
  Single PDF with custom output:
    python pipeline.py report.pdf --output clean_report.md
  
  Batch process folder:
    python pipeline.py --input-folder ./pdfs --output-folder ./markdown
  
  With custom settings:
    python pipeline.py report.pdf --images-dir ./my_images --threshold 3 --format paragraph
  
  Keep duplicate images (don't delete):
    python pipeline.py report.pdf --keep-duplicates

Environment:
  Set SCALEWAY_API_KEY environment variable with your API key
        """
    )
    
    parser.add_argument('pdf', nargs='?', help='Input PDF file')
    parser.add_argument('--output', help='Output markdown file')
    parser.add_argument('--input-folder', help='Folder containing PDF files')
    parser.add_argument('--output-folder', help='Folder for output markdown files')
    parser.add_argument('--images-dir', default='./images', 
                       help='Base directory for images (default: ./images)')
    parser.add_argument('--api-key', help='API key for image description service (or set SCALEWAY_API_KEY env var)')
    parser.add_argument('--api-url', help='Override image description API base URL')
    parser.add_argument('--model', help='Override image description model name')
    parser.add_argument('--threshold', type=int, default=5,
                       help='Image similarity threshold (default: 5)')
    parser.add_argument('--format', dest='format_style',
                       choices=['blockquote', 'paragraph', 'section', 'inline'],
                       default='blockquote',
                       help='Description format style (default: blockquote)')
    parser.add_argument('--keep-duplicates', action='store_true',
                       help='Keep duplicate images (don\'t delete them)')
    parser.add_argument('--image-heavy-threshold', type=int, default=30,
                       help='Word count below which a page with images is image-heavy (default: 30)')
    parser.add_argument('--prompt-mode', choices=['describe', 'transcribe'], default='describe',
                       help='Pixtral prompt mode: describe (default) or transcribe (for slides)')
    parser.add_argument('--quiet', action='store_true',
                       help='Suppress verbose output')

    args = parser.parse_args()
    
    try:
        pipeline = PDFPipeline(verbose=not args.quiet)
        
        # Batch processing
        if args.input_folder and args.output_folder:
            results = pipeline.process_folder(
                args.input_folder,
                args.output_folder,
                images_dir=args.images_dir,
                api_key=args.api_key,
                api_url=args.api_url,
                model=args.model,
                threshold=args.threshold,
                format_style=args.format_style,
                keep_duplicates=args.keep_duplicates,
                image_heavy_threshold=args.image_heavy_threshold,
                prompt_mode=args.prompt_mode
            )
            
            # Check if any failed
            failed = [k for k, v in results.items() if not v]
            if failed:
                print(f"\n⚠ Some files failed: {', '.join(failed)}")
                sys.exit(1)
        
        # Single file processing
        elif args.pdf:
            success = pipeline.process_single_pdf(
                args.pdf,
                output_md=args.output,
                images_dir=args.images_dir,
                api_key=args.api_key,
                api_url=args.api_url,
                model=args.model,
                threshold=args.threshold,
                format_style=args.format_style,
                keep_duplicates=args.keep_duplicates,
                image_heavy_threshold=args.image_heavy_threshold,
                prompt_mode=args.prompt_mode
            )
            
            if not success:
                sys.exit(1)
        
        else:
            parser.print_help()
            sys.exit(1)
    
    except KeyboardInterrupt:
        print("\n\n⚠ Pipeline interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ Pipeline error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
