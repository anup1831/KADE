from __future__ import annotations
import csv, io, json, subprocess
from collections import defaultdict
from pathlib import Path
from PIL import Image, ImageEnhance, ImageOps, ImageStat
from kade.core.paths import DATA, CONFIG, REPORTS, ensure_directories
from .models import Capture

RAW_EXTS = {'.nef','.cr2','.cr3','.arw','.dng','.raf','.orf','.rw2'}
STANDARD_EXTS = {'.jpg','.jpeg','.png','.webp','.tif','.tiff'}
JPEG_EXTS = {'.jpg','.jpeg'}

class ImageStudioEngine:
    def __init__(self):
        ensure_directories()
        cfg = json.loads((CONFIG/'image_profiles.json').read_text())
        self.processing = cfg['processing']
        self.exports = cfg['exports']

    def scan_folder(self, folder: Path):
        groups = defaultdict(list)
        for p in sorted(folder.iterdir()):
            if p.is_file() and p.suffix.lower() in RAW_EXTS | STANDARD_EXTS:
                groups[p.stem.lower()].append(p)
        captures=[]
        for stem, items in sorted(groups.items()):
            raws=[p for p in items if p.suffix.lower() in RAW_EXTS]
            standards=[p for p in items if p.suffix.lower() in STANDARD_EXTS]
            jpgs=[p for p in standards if p.suffix.lower() in JPEG_EXTS]
            if raws and jpgs: captures.append(Capture(stem,'raw+jpeg',raws[0],jpgs[0]))
            elif raws: captures.append(Capture(stem,'raw',raws[0],None))
            elif standards: captures.append(Capture(stem,'standard',None,standards[0]))
        return captures

    def _native_raw_convert(self, path: Path):
        out = DATA/'work/raw_converted'/f'{path.stem}_raw.jpg'
        cmd=['sips','-s','format','jpeg','-s','formatOptions','best',str(path),'--out',str(out)]
        r=subprocess.run(cmd,capture_output=True,text=True)
        if r.returncode != 0 or not out.exists():
            raise RuntimeError(r.stderr.strip() or f'RAW conversion failed for {path.name}')
        return out

    def _remove_background(self, image: Image.Image):
        try:
            from rembg import remove
        except ImportError as exc:
            raise RuntimeError('Background removal needs rembg. Run: pip install "rembg[cpu]"') from exc
        b=io.BytesIO(); image.convert('RGBA').save(b,'PNG')
        return Image.open(io.BytesIO(remove(b.getvalue()))).convert('RGBA')

    @staticmethod
    def _luma(image):
        s=image.convert('RGB'); s.thumbnail((400,400), Image.Resampling.LANCZOS)
        return float(ImageStat.Stat(s.convert('L')).mean[0])

    def _adjust(self, image):
        p=self.processing; cur=max(self._luma(image),1.0)
        factor=1+((p['brightness_target']/cur)-1)*p['brightness_strength']
        factor=max(.86,min(1.18,factor))
        image=ImageEnhance.Brightness(image).enhance(factor)
        image=ImageEnhance.Contrast(image).enhance(p['contrast'])
        return ImageEnhance.Sharpness(image).enhance(p['sharpness'])

    def _background(self, bg_path):
        p=self.processing; size=(p['canvas_width'],p['canvas_height'])
        if bg_path:
            with Image.open(bg_path) as bg:
                return ImageOps.fit(ImageOps.exif_transpose(bg).convert('RGB'), size, method=Image.Resampling.LANCZOS)
        c=p['background_color'].lstrip('#'); rgb=tuple(int(c[i:i+2],16) for i in (0,2,4))
        return Image.new('RGB',size,rgb)

    def _compose(self, image, bg_path, extracted):
        p=self.processing; canvas=self._background(bg_path)
        max_size=(int(p['canvas_width']*p['product_fill_ratio']), int(p['canvas_height']*p['product_fill_ratio']))
        if extracted:
            subject=image.convert('RGBA'); bbox=subject.getchannel('A').getbbox()
            if bbox: subject=subject.crop(bbox)
            subject.thumbnail(max_size, Image.Resampling.LANCZOS)
            pos=((canvas.width-subject.width)//2,(canvas.height-subject.height)//2)
            canvas.paste(subject,pos,subject)
        else:
            fitted=ImageOps.contain(image.convert('RGB'),max_size,Image.Resampling.LANCZOS)
            pos=((canvas.width-fitted.width)//2,(canvas.height-fitted.height)//2)
            canvas.paste(fitted,pos)
        return canvas

    @staticmethod
    def _save(image, target, max_kb):
        target.parent.mkdir(parents=True,exist_ok=True)
        for q in range(92,64,-3):
            b=io.BytesIO(); image.convert('RGB').save(b,'JPEG',quality=q,optimize=True,progressive=True)
            if b.tell() <= max_kb*1024 or q <= 65:
                target.write_bytes(b.getvalue()); return b.tell()/1024
        raise RuntimeError('JPEG export failed')

    def process_batch(self, folder: Path, background: Path|None, remove_background: bool, progress=None):
        captures=self.scan_folder(folder); rows=[]
        for i,c in enumerate(captures,1):
            source=c.preview; stype=c.status
            try:
                if source is None and c.raw_master:
                    source=self._native_raw_convert(c.raw_master); stype='raw-native'
                if source is None: raise RuntimeError('No usable source image')
                with Image.open(source) as opened:
                    image=ImageOps.exif_transpose(opened); image.load()
                before=self._luma(image); extracted=False
                if remove_background:
                    image=self._remove_background(image); extracted=True
                final=self._adjust(self._compose(image,background,extracted))
                needs=before<self.processing['manual_review_min_luminance'] or before>self.processing['manual_review_max_luminance']
                dest=DATA/('work/review' if needs else 'work/processed')/f'{c.photo_id}_processed.jpg'
                size=self._save(final,dest,self.processing['max_size_kb'])
                row={'photo_id':c.photo_id,'source':str(source),'source_type':stype,'output':str(dest),'queue':'review' if needs else 'processed','size_kb':f'{size:.1f}','status':'success','error':''}
            except Exception as exc:
                row={'photo_id':c.photo_id,'source':str(source or c.raw_master or ''),'source_type':stype,'output':'','queue':'review','size_kb':'','status':'failed','error':str(exc)}
            rows.append(row)
            if progress: progress(i,len(captures),f"{c.photo_id}: {row['status']}")
        self._report(REPORTS/'process_report.csv',rows)
        return rows

    def export_approved(self, progress=None):
        approved=DATA/'work/approved'
        images=[p for p in sorted(approved.iterdir()) if p.is_file() and p.suffix.lower() in STANDARD_EXTS]
        rows=[]; total=max(1,len(images)*len(self.exports)); done=0
        for src in images:
            with Image.open(src) as opened: image=ImageOps.exif_transpose(opened).convert('RGB')
            for name,p in self.exports.items():
                out=DATA/'exports'/name/f'{src.stem}_{name}.jpg'
                resized=ImageOps.fit(image,(p['width'],p['height']),method=Image.Resampling.LANCZOS)
                size=self._save(resized,out,p['max_size_kb']); done+=1
                rows.append({'source':str(src),'profile':name,'output':str(out),'size_kb':f'{size:.1f}'})
                if progress: progress(done,total,f'{src.name} → {name}')
        self._report(REPORTS/'export_report.csv',rows)
        return rows

    @staticmethod
    def _report(path, rows):
        if not rows: return
        with path.open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
