"""
Painel de Desempenho - Otimizado para Dell Inspiron 15 (série 3000)
Funcionalidades:
- Monitor em tempo real: CPU, RAM, Disco, GPU (se disponível)
- Monitor de bateria (Win32_Battery)
- Tentativa de leitura de temperaturas via WMI / sensors do psutil
- Verificação simples de ventoinha / alerta de superaquecimento
- Abas: Monitor, Processos, Ferramentas, Notebook (bateria/energia)
- Limpeza de temporários, limpeza de cache básico de navegadores (Windows), matar processos
- Turbo Boost (combinação de ações) pensado para notebooks Dell
Observações:
- Execute como Administrador para melhores resultados (powercfg, matar processos)
- Pode necessitar do Dell Command Monitor / Dell Power Manager para sensores Dell específicos
"""

import os
import platform
import shutil
import subprocess
import threading
import time
from collections import deque
from tkinter import messagebox, ttk
import tkinter as tk

# libs externas
import psutil
try:
    import GPUtil
except Exception:
    GPUtil = None

# WMI para Windows (sensores, bateria)
WMI_AVAILABLE = False
try:
    import wmi
    WMI_AVAILABLE = True
except Exception:
    WMI_AVAILABLE = False

# --- Configurações ---
REFRESH_MS = 2000           # atualização da UI
GRAPH_POINTS = 40
TEMP_ALERT_C = 80.0        # alerta de superaquecimento (°C) — ajustar se quiser

# --- Funções de utilidade e sistema ---

def run_cmd(cmd):
    """Executa comando e retorna stdout. Usado para wmic fallback."""
    try:
        res = subprocess.check_output(cmd, shell=True, stderr=subprocess.DEVNULL, universal_newlines=True)
        return res.strip()
    except Exception:
        return ""

def set_power_scheme_high_performance():
    """Ativa modo alto desempenho via powercfg (Windows)."""
    if platform.system() != "Windows":
        return False, "Disponível apenas no Windows."
    try:
        # SCHEME_MIN é padrão para High performance em alguns sistemas; se não funcionar pode listar e escolher
        subprocess.check_call("powercfg /S SCHEME_MIN", shell=True)
        return True, "Modo Alto Desempenho ativado."
    except subprocess.CalledProcessError:
        # fallback: tentar ativar usando GUID de máximo desempenho se existir
        try:
            # lista esquemas e tenta achar 'High performance' e ativar
            out = run_cmd("powercfg /L")
            for line in out.splitlines():
                if "High performance" in line or "Alto desempenho" in line:
                    guid = line.strip().split()[3] if len(line.strip().split()) >= 4 else None
                    if guid:
                        subprocess.check_call(f"powercfg /S {guid}", shell=True)
                        return True, "Modo Alto Desempenho ativado (fallback)."
        except Exception:
            pass
    return False, "Não foi possível ativar modo alto desempenho (verifique permissões)."

def get_battery_info():
    """Retorna dict com bateria: percent, status (Charging/Discharging/Idle), time_estimate (minutos ou None)"""
    if platform.system() != "Windows":
        return {"present": False}
    # tenta via psutil
    try:
        batt = psutil.sensors_battery()
        if batt is None:
            return {"present": False}
        percent = round(batt.percent, 1)
        plugged = batt.power_plugged
        secs_left = batt.secsleft if hasattr(batt, "secsleft") else None
        minutes = None
        if secs_left is not None and secs_left not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
            minutes = int(secs_left / 60)
        status = "Carregando" if plugged else "Descarregando"
        if not plugged and percent >= 99:
            status = "Pronto"
        return {"present": True, "percent": percent, "plugged": plugged, "status": status, "minutes_left": minutes}
    except Exception:
        # fallback via WMI / Win32_Battery
        if WMI_AVAILABLE:
            try:
                c = wmi.WMI(namespace="root\\cimv2")
                bats = c.Win32_Battery()
                if len(bats) == 0:
                    return {"present": False}
                b = bats[0]
                percent = int(getattr(b, "EstimatedChargeRemaining", 0))
                status_code = int(getattr(b, "BatteryStatus", 0))
                status_map = {1:"Descarregando",2:"Carregando",3:"Desconhecido",4:"Crítico",5:"Baixa",6:"OK",7:"Pronto",8:"Verificação",9:"Carregando e Alto desempenho"}
                status = status_map.get(status_code, "Desconhecido")
                return {"present": True, "percent": percent, "plugged": False, "status": status, "minutes_left": None}
            except Exception:
                return {"present": False}
        return {"present": False}

def get_temp_via_wmi():
    """Tenta ler temperatura via WMI (MSAcpi_ThermalZoneTemperature) — retorna °C ou None."""
    if not WMI_AVAILABLE:
        return None
    try:
        c = wmi.WMI(namespace="root\\wmi")
        temps = c.MSAcpi_ThermalZoneTemperature()
        if temps:
            # value is in tenths of Kelvin
            t = temps[0].CurrentTemperature
            if t and t != 0:
                celsius = (t / 10.0) - 273.15
                return round(celsius, 1)
    except Exception:
        pass
    return None

def get_temp_via_psutil():
    """Tenta psutil.sensors_temperatures (se disponível)"""
    try:
        temps = psutil.sensors_temperatures()
        if not temps:
            return None
        # procura por chaves comuns
        for key in ("coretemp", "acpitz", "cpu-therm"):
            if key in temps:
                entries = temps[key]
                if entries:
                    return round(entries[0].current, 1)
        # pega a primeira entrada disponível
        for entries in temps.values():
            if entries:
                return round(entries[0].current, 1)
    except Exception:
        pass
    return None

def get_gpu_info():
    """Retorna dict com uso e memória se GPUtil estiver instalado e houver GPU"""
    if GPUtil is None:
        return {"available": False}
    try:
        gpus = GPUtil.getGPUs()
        if not gpus:
            return {"available": False}
        g = gpus[0]
        return {"available": True, "load": round(g.load * 100, 1), "mem_total": g.memoryTotal, "mem_used": g.memoryUsed}
    except Exception:
        return {"available": False}

# --- Interface gráfica principal (Tkinter) ---

class InspironPanel:
    def __init__(self, root):
        self.root = root
        root.title("Dell Inspiron 15 - Painel de Desempenho")
        root.geometry("900x720")

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(expand=True, fill="both")

        # Frames para abas
        self.frame_monitor = ttk.Frame(self.notebook)
        self.frame_proc = ttk.Frame(self.notebook)
        self.frame_tools = ttk.Frame(self.notebook)
        self.frame_notebook = ttk.Frame(self.notebook)

        self.notebook.add(self.frame_monitor, text="📊 Monitor")
        self.notebook.add(self.frame_proc, text="⚙️ Processos")
        self.notebook.add(self.frame_tools, text="🛠 Ferramentas")
        self.notebook.add(self.frame_notebook, text="💼 Notebook (Dell)")

        # --- Monitor ---
        top_frame = ttk.Frame(self.frame_monitor)
        top_frame.pack(fill="x", pady=6)

        self.lbl_cpu = ttk.Label(top_frame, text="CPU: --", font=("Segoe UI", 12))
        self.lbl_cpu.pack(side="left", padx=8)
        self.lbl_ram = ttk.Label(top_frame, text="RAM: --", font=("Segoe UI", 12))
        self.lbl_ram.pack(side="left", padx=8)
        self.lbl_disk = ttk.Label(top_frame, text="Disco: --", font=("Segoe UI", 12))
        self.lbl_disk.pack(side="left", padx=8)
        self.lbl_temp = ttk.Label(top_frame, text="Temp: --", font=("Segoe UI", 12))
        self.lbl_temp.pack(side="left", padx=8)
        self.lbl_gpu = ttk.Label(top_frame, text="GPU: --", font=("Segoe UI", 12))
        self.lbl_gpu.pack(side="left", padx=8)

        # Gráficos (matplotlib integrado)
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        import matplotlib.pyplot as plt
        self.plt = plt

        self.cpu_data = deque([0]*GRAPH_POINTS, maxlen=GRAPH_POINTS)
        self.ram_data = deque([0]*GRAPH_POINTS, maxlen=GRAPH_POINTS)
        self.gpu_data = deque([0]*GRAPH_POINTS, maxlen=GRAPH_POINTS)

        self.fig, (self.ax1, self.ax2, self.ax3) = self.plt.subplots(3, 1, figsize=(8,6), dpi=90)
        self.fig.tight_layout(pad=2.5)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.frame_monitor)
        self.canvas.get_tk_widget().pack(expand=True, fill="both", pady=6)

        # --- Processos ---
        self.tree = ttk.Treeview(self.frame_proc, columns=("pid","name","cpu","ram"), show="headings")
        self.tree.heading("pid", text="PID")
        self.tree.heading("name", text="Nome")
        self.tree.heading("cpu", text="CPU %")
        self.tree.heading("ram", text="RAM %")
        self.tree.pack(expand=True, fill="both", pady=6)

        btn_frame = ttk.Frame(self.frame_proc)
        btn_frame.pack(fill="x")
        ttk.Button(btn_frame, text="🔄 Atualizar Lista", command=self.update_process_list).pack(side="left", padx=6, pady=6)
        ttk.Button(btn_frame, text="❌ Matar Selecionado", command=self.kill_selected_process).pack(side="left", padx=6, pady=6)

        # --- Ferramentas ---
        ttk.Button(self.frame_tools, text="🧹 Limpar Temporários", command=self.clean_temp).pack(pady=6)
        ttk.Button(self.frame_tools, text="🌐 Limpar Cache Navegadores (Básico)", command=self.clean_browser_cache).pack(pady=6)
        ttk.Button(self.frame_tools, text="⚡ Ativar Alto Desempenho (powercfg)", command=self.toggle_high_perf).pack(pady=6)
        ttk.Button(self.frame_tools, text="🚀 TURBO BOOST (Notebook)", command=self.turbo_boost).pack(pady=6)
        ttk.Label(self.frame_tools, text="Aviso: algumas ações precisam de permissão de Administrador.").pack(pady=6)

        # --- Notebook (Dell) ---
        self.batt_label = ttk.Label(self.frame_notebook, text="Bateria: --", font=("Segoe UI", 12))
        self.batt_label.pack(pady=6)

        self.charge_mode_label = ttk.Label(self.frame_notebook, text="Modo de Carga Dell: Desconhecido", font=("Segoe UI", 11))
        self.charge_mode_label.pack(pady=6)

        ttk.Button(self.frame_notebook, text="Verificar sensores Dell (WMI)", command=self.check_dell_sensors).pack(pady=6)
        ttk.Button(self.frame_notebook, text="Aviso de ventoinha/temperatura (configurar)", command=self.configure_temp_alert).pack(pady=6)

        # internal state
        self.temp_alert_threshold = TEMP_ALERT_C
        self.running = True

        # Start background updater
        self.root.after(100, self.update_loop)

    # --- Ações/funcs --- #

    def update_loop(self):
        """Atualiza UI e gráfico a cada REFRESH_MS"""
        try:
            # gather stats
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            disk = psutil.disk_usage(os.environ.get("SYSTEMDRIVE", "C:") + "\\").percent

            # temp: try several sources
            temp = get_temp_via_psutil()
            if temp is None:
                temp = get_temp_via_wmi()
            if temp is None:
                # last resort: try WMIC (may not be available)
                wmic_out = run_cmd("wmic /namespace:\\\\root\\wmi PATH MSAcpi_ThermalZoneTemperature get CurrentTemperature 2>NUL")
                # parse numeric
                try:
                    parts = [p for p in wmic_out.split() if p.isdigit()]
                    if parts:
                        t = float(parts[0])
                        temp = round((t/10.0) - 273.15, 1)
                except Exception:
                    temp = None

            gpu_info = get_gpu_info()

            # update labels
            self.lbl_cpu.config(text=f"CPU: {cpu:.1f}%")
            self.lbl_ram.config(text=f"RAM: {ram:.1f}%")
            self.lbl_disk.config(text=f"Disco: {disk:.1f}%")
            self.lbl_temp.config(text=f"Temp: {str(temp)+' °C' if temp is not None else 'N/D'}")
            if gpu_info.get("available"):
                self.lbl_gpu.config(text=f"GPU: {gpu_info['load']}% | VRAM {gpu_info['mem_used']}/{gpu_info['mem_total']}MB")
                gpu_val = gpu_info['load']
            else:
                self.lbl_gpu.config(text="GPU: N/D")
                gpu_val = 0.0

            # graphs
            self.cpu_data.append(cpu)
            self.ram_data.append(ram)
            self.gpu_data.append(gpu_val)

            self.ax1.clear()
            self.ax1.plot(list(self.cpu_data))
            self.ax1.set_title("CPU % (últimos pontos)")
            self.ax1.set_ylim(0, 100)

            self.ax2.clear()
            self.ax2.plot(list(self.ram_data))
            self.ax2.set_title("RAM % (últimos pontos)")
            self.ax2.set_ylim(0, 100)

            self.ax3.clear()
            self.ax3.plot(list(self.gpu_data))
            self.ax3.set_title("GPU % (últimos pontos)")
            self.ax3.set_ylim(0, 100)

            self.canvas.draw()

            # battery
            batt = get_battery_info()
            if batt.get("present"):
                status = batt.get("status", "N/D")
                percent = batt.get("percent", 0)
                minutes = batt.get("minutes_left")
                mtext = f"Bateria: {percent}% | {status}"
                if minutes is not None:
                    mtext += f" | ~{minutes} min restantes"
                self.batt_label.config(text=mtext)
            else:
                self.batt_label.config(text="Bateria: Não detectada")

            # temp alert
            if temp is not None and temp >= self.temp_alert_threshold:
                # exibe alerta (não repetitivo: exibe modal)
                messagebox.showwarning("Alerta de Temperatura",
                                       f"Temperatura alta detectada: {temp} °C\nRecomenda-se verificar ventilação / dissipador.")
                # reduzir disparos: aumenta limiar temporariamente
                self.temp_alert_threshold = temp + 8

        except Exception as e:
            print("Erro update_loop:", e)

        if self.running:
            self.root.after(REFRESH_MS, self.update_loop)

    def update_process_list(self):
        """Popula lista de processos ordenada por uso de RAM decrescente"""
        for item in self.tree.get_children():
            self.tree.delete(item)
        procs = []
        for p in psutil.process_iter(['pid','name','cpu_percent','memory_percent']):
            try:
                procs.append((p.info['memory_percent'], p.info['cpu_percent'], p.info['pid'], p.info['name']))
            except Exception:
                pass
        procs.sort(reverse=True)
        for mem, cpu, pid, name in procs[:200]:
            self.tree.insert("", "end", values=(pid, name, f"{cpu}%", f"{mem:.1f}%"))

    def kill_selected_process(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Matar Processo", "Selecione um processo na lista.")
            return
        try:
            pid = int(self.tree.item(sel[0])['values'][0])
            psutil.Process(pid).kill()
            messagebox.showinfo("Matar Processo", f"Processo {pid} finalizado.")
            self.update_process_list()
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível finalizar o processo: {e}")

    def clean_temp(self):
        """Limpa pasta TEMP do usuário (cuidado)"""
        try:
            temp_dir = os.environ.get("TEMP", None) or os.environ.get("TMP", None)
            if not temp_dir or not os.path.exists(temp_dir):
                messagebox.showerror("Limpeza", "Pasta temporária não encontrada.")
                return
            # remover arquivos dentro, evitando remover a pasta em si
            removed = 0
            for filename in os.listdir(temp_dir):
                file_path = os.path.join(temp_dir, filename)
                try:
                    if os.path.isfile(file_path) or os.path.islink(file_path):
                        os.unlink(file_path)
                        removed += 1
                    elif os.path.isdir(file_path):
                        shutil.rmtree(file_path)
                        removed += 1
                except Exception:
                    pass
            messagebox.showinfo("Limpeza", f"Limpeza concluída. Itens removidos: {removed}")
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao limpar temporários: {e}")

    def clean_browser_cache(self):
        """Limpeza básica de cache para navegadores comuns (pode não limpar totalmente)."""
        removidos = 0
        try:
            user = os.path.expanduser("~")
            paths = [
                os.path.join(user, "AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cache"),
                os.path.join(user, "AppData\\Local\\Microsoft\\Edge\\User Data\\Default\\Cache"),
            ]
            # Firefox profiles são mais complexos - limpa pastas 'cache2' em profiles
            ff_profiles = os.path.join(user, "AppData\\Local\\Mozilla\\Firefox\\Profiles")
            if os.path.exists(ff_profiles):
                for d in os.listdir(ff_profiles):
                    p = os.path.join(ff_profiles, d, "cache2")
                    paths.append(p)
            for p in paths:
                if os.path.exists(p):
                    try:
                        shutil.rmtree(p)
                        removidos += 1
                    except Exception:
                        pass
            messagebox.showinfo("Limpeza", f"Cache limpo em {removidos} localizações (básico).")
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao limpar cache: {e}")

    def toggle_high_perf(self):
        ok, msg = set_power_scheme_high_performance()
        if ok:
            messagebox.showinfo("Power", msg)
        else:
            messagebox.showwarning("Power", msg)

    def turbo_boost(self):
        """Combina ações seguras para otimizar notebook rapidamente"""
        # roda em thread para não travar UI
        def job():
            try:
                # 1) limpar temporários
                self.clean_temp()
                # 2) limpar cache de navegadores
                self.clean_browser_cache()
                # 3) atualizar lista de processos e matar processos com uso alto de RAM (configurável)
                killed = 0
                for p in psutil.process_iter(['pid','name','memory_percent']):
                    try:
                        if p.info['memory_percent'] and p.info['memory_percent'] > 12.0:
                            p.kill()
                            killed += 1
                    except Exception:
                        pass
                # 4) ativar alto desempenho
                set_power_scheme_high_performance()
                messagebox.showinfo("Turbo Boost", f"Turbo concluído. Processos finalizados: {killed}")
                self.update_process_list()
            except Exception as e:
                messagebox.showerror("Turbo Boost", f"Erro durante Turbo: {e}")

        threading.Thread(target=job, daemon=True).start()

    def check_dell_sensors(self):
        """Tenta coletar dados específicos Dell via WMI (se disponível)"""
        if not WMI_AVAILABLE:
            messagebox.showwarning("WMI", "Módulo WMI não instalado. Instale 'wmi' via pip.")
            return
        try:
            # tenta namespace root\dcim if Dell Command Monitor instalado
            dell_ns = ["root\\dcim\\sysman", "root\\wmi", "root\\cimv2"]
            found = False
            details = []
            for ns in dell_ns:
                try:
                    c = wmi.WMI(namespace=ns)
                    # pesquisa por classes Dell conhecidas
                    for cls in ["DellBIOSProvider", "DCIM_Battery", "DCIM_ThermalZone", "DCIM_Fan"]:
                        try:
                            objs = getattr(c, cls)()
                            if objs:
                                found = True
                                details.append(f"Namespace {ns} -> Classe {cls}: {len(objs)} objetos")
                        except Exception:
                            pass
                except Exception:
                    pass
            if found:
                messagebox.showinfo("Dell Sensors", "Foram encontrados dados Dell via WMI:\n" + "\n".join(details))
            else:
                messagebox.showinfo("Dell Sensors", "Nenhum dado Dell específico encontrado. Considere instalar 'Dell Command | Monitor' ou 'Dell Power Manager'.")
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao checar sensores Dell: {e}")

    def configure_temp_alert(self):
        def apply():
            try:
                v = float(entry.get())
                self.temp_alert_threshold = v
                cfg_win.destroy()
                messagebox.showinfo("Config", f"Limiar de temperatura ajustado para {v} °C")
            except Exception:
                messagebox.showerror("Erro", "Digite um valor numérico válido.")
        cfg_win = tk.Toplevel(self.root)
        cfg_win.title("Configurar alerta de temperatura")
        ttk.Label(cfg_win, text="Limiar (°C):").pack(pady=6)
        entry = ttk.Entry(cfg_win)
        entry.insert(0, str(self.temp_alert_threshold))
        entry.pack(pady=6)
        ttk.Button(cfg_win, text="Aplicar", command=apply).pack(pady=6)


def main():
    root = tk.Tk()
    app = InspironPanel(root)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    app.running = False

if __name__ == "__main__":
    main()
