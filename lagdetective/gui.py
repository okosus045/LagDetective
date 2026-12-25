"""Native Tk desktop UI; no webview or network. Sampling runs off the UI thread."""
from collections import deque
import queue
import threading
import time
from .core import Recorder, collect
from .cli import summary, save_report, percent, human_bytes


BG="#10151c"
PANEL="#1a2430"
LINE="#2f4152"
TEXT="#e8eef5"
MUTED="#9aabbc"
TEAL="#5bd5c5"
BLUE="#83b9fc"
AMBER="#f3bf75"
RED="#f38a8a"


def launch(interval,window):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    root=tk.Tk()
    root.title("LagDetective")
    root.configure(bg=BG)
    root.geometry("850x650")
    root.minsize(630,550)

    style=ttk.Style(root)
    style.theme_use("clam")
    style.configure(".",background=BG,foreground=TEXT,font=("Segoe UI",10))
    style.configure("TFrame",background=BG)
    style.configure("Panel.TFrame",background=PANEL)
    style.configure("Title.TLabel",font=("Segoe UI",22,"bold"),foreground=TEXT,background=BG)
    style.configure("Muted.TLabel",foreground=MUTED,background=BG)
    style.configure("CardTitle.TLabel",foreground=MUTED,background=PANEL,font=("Segoe UI",10))
    style.configure("CardValue.TLabel",foreground=TEXT,background=PANEL,font=("Segoe UI",19,"bold"))
    style.configure("TButton",background=PANEL,foreground=TEXT,padding=(11,8),bordercolor=LINE,relief="flat")
    style.map("TButton",background=[("active",LINE),("disabled",BG)],foreground=[("disabled",MUTED)])
    style.configure("Primary.TButton",background=TEAL,foreground=BG,font=("Segoe UI",10,"bold"),padding=(13,8))
    style.map("Primary.TButton",background=[("active","#80eadc"),("disabled",PANEL)],foreground=[("disabled",MUTED)])

    outer=ttk.Frame(root,padding=(22,18))
    outer.pack(fill="both",expand=True)
    heading=ttk.Frame(outer)
    heading.pack(fill="x")
    ttk.Label(heading,text="LagDetective",style="Title.TLabel").pack(side="left")
    status=tk.StringVar(value="●  NOT RECORDING")
    status_label=ttk.Label(heading,textvariable=status,foreground=MUTED)
    status_label.pack(side="right",pady=8)
    ttk.Label(outer,text=f"Freeze evidence • {int(window)}s rolling history • local only",style="Muted.TLabel").pack(anchor="w",pady=(0,12))

    metrics=tk.Frame(outer,bg=BG)
    metrics.pack(fill="x")
    cpu_var=tk.StringVar(value="—")
    ram_var=tk.StringVar(value="—")
    disk_var=tk.StringVar(value="—")
    for index,(title,var,accent) in enumerate((
        ("CPU • machine",cpu_var,TEAL),("RAM • unavailable",ram_var,BLUE),("DISK • throughput",disk_var,AMBER))):
        metrics.columnconfigure(index,weight=1,uniform="cards")
        card=ttk.Frame(metrics,style="Panel.TFrame",padding=(12,9))
        card.grid(row=0,column=index,sticky="nsew",padx=(0,8 if index<2 else 0))
        tk.Frame(card,bg=accent,height=2).pack(fill="x",pady=(0,7))
        ttk.Label(card,text=title,style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(card,textvariable=var,style="CardValue.TLabel").pack(anchor="w",pady=(3,0))

    graph=tk.Canvas(outer,bg=PANEL,highlightthickness=0,height=126)
    graph.pack(fill="x",pady=(10,0))
    graph_data=deque()
    def draw_graph(*_):
        graph.delete("all")
        w=graph.winfo_width(); h=graph.winfo_height()
        if w<10 or h<10: return
        left,right,top,bottom=40,w-12,9,h-22
        for pct in (0,25,50,75,100):
            y=bottom-(bottom-top)*pct/100
            graph.create_line(left,y,right,y,fill=LINE)
            graph.create_text(left-5,y,text=str(pct),anchor="e",fill=MUTED,font=("Segoe UI",8))
        graph.create_text(left,bottom+12,text=f"-{int(window)}s",anchor="w",fill=MUTED,font=("Segoe UI",8))
        graph.create_text(right,bottom+12,text="now",anchor="e",fill=MUTED,font=("Segoe UI",8))
        if not graph_data: return
        newest=graph_data[-1].monotonic
        for attr,color in (("ram_percent",BLUE),("cpu_percent",TEAL)):
            previous=None
            for sample in graph_data:
                value=getattr(sample,attr)
                if value is None:
                    previous=None; continue
                x=right-(right-left)*max(0,newest-sample.monotonic)/window
                y=bottom-(bottom-top)*min(100,max(0,value))/100
                if previous is not None:
                    graph.create_line(*previous,x,y,fill=color,width=2)
                previous=(x,y)
        graph.create_text(right-3,top+7,text="CPU  ",anchor="e",fill=TEAL,font=("Segoe UI",9,"bold"))
        graph.create_text(right-47,top+7,text="RAM",anchor="e",fill=BLUE,font=("Segoe UI",9,"bold"))
    graph.bind("<Configure>",draw_graph)

    buttons=ttk.Frame(outer)
    buttons.pack(fill="x",pady=(12,9))
    output=tk.Text(outer,wrap="word",height=11,bg=PANEL,fg=TEXT,insertbackground=TEXT,
                   selectbackground=LINE,relief="flat",padx=13,pady=11,font=("Consolas",10),
                   highlightthickness=1,highlightbackground=LINE)
    output.pack(fill="both",expand=True)
    def show_text(value):
        output.configure(state="normal");output.delete("1.0","end")
        output.insert("1.0",value);output.configure(state="disabled")
    show_text("01  Start recording before opening the app or game.\n\n"
              "02  After a freeze, click Mark freeze to inspect the recent window.\n\n"
              "03  Stop recording at any time. Save report exports only when asked.\n\n"
              "Resource observations do not prove the cause of a freeze.")
    footer=tk.StringVar(value="Ready • no report written")
    ttk.Label(outer,textvariable=footer,style="Muted.TLabel").pack(anchor="w",pady=(7,0))

    lock=threading.Lock()
    updates=queue.Queue(maxsize=1)
    state={"recorder":None,"run_id":0,"stop":None,"running":False,"marker":None,"report":None}

    def send_update(run_id,value):
        try: updates.put_nowait((run_id,value))
        except queue.Full:
            try: updates.get_nowait()
            except queue.Empty: pass
            try: updates.put_nowait((run_id,value))
            except queue.Full: pass

    def worker(recorder,stop,run_id):
        try:
            next_sample=time.monotonic()
            while not stop.is_set():
                raw=collect()
                if stop.is_set(): return
                with lock: sample=recorder.tick(raw)
                if sample is not None: send_update(run_id,sample)
                next_sample=max(next_sample+interval,time.monotonic()+.01)
                if stop.wait(max(0,next_sample-time.monotonic())): return
        except Exception as exc:
            send_update(run_id,exc)

    def start():
        if state["running"]: return
        state["recorder"]=Recorder(window)
        state["run_id"]+=1
        state["stop"]=threading.Event()
        state["running"]=True
        state["marker"]=None
        state["report"]=None
        graph_data.clear();draw_graph()
        cpu_var.set("—");ram_var.set("—");disk_var.set("—")
        status.set("●  RECORDING");status_label.configure(foreground=TEAL)
        footer.set("Recording in memory • Ctrl+M marks a freeze")
        start_btn.configure(state="disabled");stop_btn.configure(state="normal")
        mark_btn.configure(state="normal");save_btn.configure(state="normal")
        threading.Thread(target=worker,args=(state["recorder"],state["stop"],state["run_id"]),daemon=True).start()

    def stop():
        if not state["running"]: return
        state["stop"].set()
        state["running"]=False
        state["marker"]=time.monotonic()
        status.set("●  STOPPED");status_label.configure(foreground=AMBER)
        footer.set("Recording stopped • history held in memory")
        start_btn.configure(state="normal");stop_btn.configure(state="disabled")
        mark()

    def mark():
        recorder=state["recorder"]
        if recorder is None:return
        marker=time.monotonic() if state["running"] else state["marker"]
        with lock: report=recorder.history.report(marker,interval)
        state["report"]=report
        show_text(summary(report))
        footer.set(f"Marked • {report['sample_count']} samples • report not exported")
    def save():
        if state["recorder"] is None: return
        if state["report"] is None: mark()
        path=filedialog.asksaveasfilename(defaultextension=".json",filetypes=[("JSON report","*.json")])
        if path:
            try: save_report(state["report"],path)
            except OSError as exc: messagebox.showerror("Could not save",str(exc))
            else: footer.set("Report saved locally")
    start_btn=ttk.Button(buttons,text="▶  Start",style="Primary.TButton",command=start)
    start_btn.pack(side="left",padx=(0,7))
    stop_btn=ttk.Button(buttons,text="■  Stop",command=stop,state="disabled")
    stop_btn.pack(side="left",padx=(0,7))
    mark_btn=ttk.Button(buttons,text="Mark freeze  Ctrl+M",command=mark,state="disabled")
    mark_btn.pack(side="left",padx=(0,7))
    save_btn=ttk.Button(buttons,text="Save report",command=save,state="disabled")
    save_btn.pack(side="right")
    root.bind("<Control-m>",lambda _: mark())
    def pulse():
        try: rid,val=updates.get_nowait()
        except queue.Empty: pass
        else:
            if rid==state["run_id"] and state["running"]:
                if isinstance(val,Exception):
                    stop()
                    status.set("●  SAMPLER ERROR");status_label.configure(foreground=RED)
                    footer.set("Sampling failed: "+str(val))
                else:
                    cpu_var.set(percent(val.cpu_percent));ram_var.set(percent(val.ram_percent))
                    disk_var.set(human_bytes(val.disk_bytes_per_sec) + "/s" if val.disk_bytes_per_sec is not None else "n/a")
                    graph_data.append(val)
                    while graph_data and val.monotonic-graph_data[0].monotonic>=window:
                        graph_data.popleft()
                    draw_graph()
        root.after(100,pulse)
    def close():
        if state["stop"] is not None: state["stop"].set()
        root.destroy()
    root.protocol("WM_DELETE_WINDOW",close)
    pulse()
    root.mainloop()
    return 0
