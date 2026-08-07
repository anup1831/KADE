from __future__ import annotations
import subprocess, threading, tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from kade.core.paths import DATA, ensure_directories
from kade.modules.image_studio.engine import ImageStudioEngine

class KADEApp(tk.Tk):
    def __init__(self):
        super().__init__(); ensure_directories(); self.engine=ImageStudioEngine()
        self.title('KADE — Kiditors'); self.geometry('920x650'); self.minsize(820,580)
        self.input_folder=tk.StringVar(value=str(DATA/'inbox')); self.background_file=tk.StringVar(value='')
        self.remove_background=tk.BooleanVar(value=False); self.status_text=tk.StringVar(value='Ready')
        self._build()

    def _build(self):
        h=ttk.Frame(self); h.pack(fill='x',padx=22,pady=(18,8))
        ttk.Label(h,text='KADE',font=('Helvetica',24,'bold')).pack(anchor='w')
        ttk.Label(h,text='Kiditors Image Studio — Phase 1').pack(anchor='w')
        s=ttk.LabelFrame(self,text='Batch'); s.pack(fill='x',padx=22,pady=10)
        ttk.Label(s,text='Input folder').grid(row=0,column=0,sticky='w',padx=10,pady=8)
        ttk.Entry(s,textvariable=self.input_folder).grid(row=0,column=1,sticky='ew',padx=8)
        ttk.Button(s,text='Choose',command=self._choose_input).grid(row=0,column=2,padx=8)
        ttk.Label(s,text='Background').grid(row=1,column=0,sticky='w',padx=10,pady=8)
        ttk.Entry(s,textvariable=self.background_file).grid(row=1,column=1,sticky='ew',padx=8)
        ttk.Button(s,text='Choose',command=self._choose_background).grid(row=1,column=2,padx=8)
        ttk.Checkbutton(s,text='Remove original background automatically',variable=self.remove_background).grid(row=2,column=1,sticky='w',padx=8,pady=8)
        s.columnconfigure(1,weight=1)
        a=ttk.Frame(self); a.pack(fill='x',padx=22,pady=8)
        actions=[('Scan',self._scan),('Process batch',self._process),('Open processed',lambda:self._open(DATA/'work/processed')),('Open review',lambda:self._open(DATA/'work/review')),('Open approved',lambda:self._open(DATA/'work/approved')),('Export approved',self._export)]
        for i,(label,cmd) in enumerate(actions):
            ttk.Button(a,text=label,command=cmd).grid(row=i//3,column=i%3,sticky='ew',padx=5,pady=5); a.columnconfigure(i%3,weight=1)
        self.progress=ttk.Progressbar(self,mode='determinate'); self.progress.pack(fill='x',padx=22,pady=(14,6))
        ttk.Label(self,textvariable=self.status_text).pack(anchor='w',padx=22)
        self.log=tk.Text(self,height=18,state='disabled'); self.log.pack(fill='both',expand=True,padx=22,pady=(8,20))

    def _choose_input(self):
        f=filedialog.askdirectory(initialdir=self.input_folder.get())
        if f: self.input_folder.set(f)
    def _choose_background(self):
        f=filedialog.askopenfilename(filetypes=[('Images','*.jpg *.jpeg *.png *.tif *.tiff *.webp')])
        if f: self.background_file.set(f)
    def _scan(self):
        try:
            caps=self.engine.scan_folder(Path(self.input_folder.get()))
            raw=sum(c.status=='raw' for c in caps); paired=sum(c.status=='raw+jpeg' for c in caps); std=sum(c.status=='standard' for c in caps)
            self._write(f'Found {len(caps)} captures — RAW: {raw}, paired: {paired}, standard: {std}')
        except Exception as e: messagebox.showerror('KADE',str(e))
    def _process(self): self._job(self._run_process,'Processing batch…')
    def _run_process(self):
        bg=Path(self.background_file.get()) if self.background_file.get() else None
        rows=self.engine.process_batch(Path(self.input_folder.get()),bg,self.remove_background.get(),self._progress)
        ok=sum(r['status']=='success' for r in rows); self.after(0,lambda:self._write(f'Batch complete — success: {ok}, failed: {len(rows)-ok}'))
    def _export(self): self._job(lambda:self.engine.export_approved(self._progress),'Exporting approved images…')
    def _job(self,fn,status):
        self.status_text.set(status); self.progress['value']=0
        def worker():
            try: fn()
            except Exception as e: self.after(0,lambda:messagebox.showerror('KADE',str(e)))
            finally: self.after(0,lambda:self.status_text.set('Ready'))
        threading.Thread(target=worker,daemon=True).start()
    def _progress(self,c,t,m): self.after(0,lambda:self._update(c,t,m))
    def _update(self,c,t,m): self.progress['maximum']=max(t,1); self.progress['value']=c; self._write(f'[{c}/{t}] {m}')
    def _write(self,m): self.log.config(state='normal'); self.log.insert('end',m+'\n'); self.log.see('end'); self.log.config(state='disabled')
    @staticmethod
    def _open(path): path.mkdir(parents=True,exist_ok=True); subprocess.run(['open',str(path)])
