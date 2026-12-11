#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Migra telefones Grandstream GRP26xx de uma rede para outra, preservando o "deslocamento" do host.

Exemplo: --origem 192.168.10.0/23 --destino 10.50.0.0/21
    192.168.10.25  -> 10.50.0.25
    192.168.11.40  -> 10.50.1.40

Por padrao e DRY-RUN: loga em cada telefone, le a config atual, salva backup e mostra o que mudaria.
Com --apply: grava IP/mascara/gateway (e servidor SIP, se --sip-novo), reinicia e espera o
telefone voltar no IP novo. --rollback restaura a partir do backup.

Senha do admin do telefone:
    export GRP_SENHA='senha'                 # mesma senha para todos
    export GRP_SENHA_MODELO='prefixo{ramal}' # senha que depende do ramal

Arquivo de alvos (CSV): ramal,ip_atual
"""
import argparse, csv, ipaddress, json, os, subprocess, sys, time
from grp_client import (GrpPhone, octetos, set_octetos,
                        P_TIPO_IP, P_IP, P_MASCARA, P_GATEWAY, P_DNS1, P_VLAN, P_SIP)

LER = [P_TIPO_IP, P_VLAN, P_SIP] + P_IP + P_MASCARA + P_GATEWAY + P_DNS1


def senha_de(ramal):
    if os.environ.get("GRP_SENHA_MODELO"):
        return os.environ["GRP_SENHA_MODELO"].format(ramal=ramal)
    if os.environ.get("GRP_SENHA"):
        return os.environ["GRP_SENHA"]
    sys.exit("Defina GRP_SENHA ou GRP_SENHA_MODELO.")


def ping(ip):
    return subprocess.call(["ping", "-c", "1", "-W", "1", ip],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


def mapear(ip, origem, destino, reservados):
    ip = ipaddress.ip_address(ip)
    if ip not in origem:
        return None
    novo = destino.network_address + (int(ip) - int(origem.network_address))
    if novo not in destino or str(novo) in reservados:
        return None
    return str(novo)


def migrar(ramal, ip, a, origem, destino, bkpdir, rel):
    lin = dict(ramal=ramal, ip_atual=ip, ip_novo="", resultado="", detalhe="")
    ph = GrpPhone(ip)
    try:
        ok, err = ph.login(senha_de(ramal))
    except Exception as e:
        ok, err = False, e
    if not ok:
        lin.update(resultado="LOGIN_FALHOU", detalhe=str(err)); rel.writerow(lin); return False

    cur = ph.ler(LER)
    novo = mapear(octetos(cur, P_IP), origem, destino, a.reservados)
    lin["ip_novo"] = novo or ""
    if cur.get(P_TIPO_IP) != "1":
        lin.update(resultado="PULADO", detalhe="nao esta em IP estatico"); rel.writerow(lin); return False
    if not novo:
        lin.update(resultado="PULADO", detalhe="fora da origem ou colide com reserva"); rel.writerow(lin); return False
    if ping(novo):
        lin.update(resultado="COLISAO", detalhe="%s ja responde" % novo); rel.writerow(lin); return False

    pmap = {}
    set_octetos(pmap, P_IP, novo)
    set_octetos(pmap, P_MASCARA, str(destino.netmask))
    set_octetos(pmap, P_GATEWAY, a.gateway)
    if a.sip_novo:
        porta = cur.get(P_SIP, "").partition(":")[2]
        pmap[P_SIP[1:]] = a.sip_novo + (":" + porta if porta else "")

    json.dump({"ramal": ramal, "ip_antigo": ip, "ip_novo": novo,
               "antes": {c: cur.get(c) for c in LER}, "pmap": pmap},
              open(os.path.join(bkpdir, "%s.json" % ramal), "w"), indent=2)
    print("%s  %s -> %s  gw %s  sip %s" % (ramal, ip, novo, a.gateway, pmap.get(P_SIP[1:], "-")))
    if not a.apply:
        lin.update(resultado="DRY-RUN"); rel.writerow(lin); return True

    ph.gravar(pmap); time.sleep(2)
    if octetos(ph.ler(P_IP), P_IP) != novo:
        lin.update(resultado="ESCRITA_NAO_CONFIRMOU"); rel.writerow(lin); return False
    ph.reiniciar()
    t0 = time.time()
    while time.time() - t0 < a.timeout:
        time.sleep(10)
        if ping(novo):
            lin.update(resultado="OK", detalhe="voltou em %ds" % (time.time() - t0)); rel.writerow(lin); return True
    lin.update(resultado="NAO_RETORNOU", detalhe="verificar no local / --rollback %s" % ramal)
    rel.writerow(lin); return False


def rollback(ramal, a):
    bks = sorted(os.path.join(r, f) for r, _, fs in os.walk(a.backups) for f in fs if f == "%s.json" % ramal)
    if not bks:
        sys.exit("Sem backup para %s" % ramal)
    b = json.load(open(bks[-1]))
    ph = GrpPhone(b["ip_novo"])
    ok, err = ph.login(senha_de(ramal))
    if not ok:
        sys.exit("Login em %s falhou: %s" % (b["ip_novo"], err))
    pmap = {c[1:]: v for c, v in b["antes"].items() if c in P_IP + P_MASCARA + P_GATEWAY + [P_SIP] and v}
    print("Rollback %s: %s -> %s" % (ramal, b["ip_novo"], b["ip_antigo"]))
    if a.apply:
        ph.gravar(pmap); time.sleep(2); ph.reiniciar()
    else:
        print("DRY-RUN. Use --apply.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--alvos", help="CSV ramal,ip_atual")
    g.add_argument("--rollback", metavar="RAMAL")
    ap.add_argument("--origem", default="192.168.10.0/23")
    ap.add_argument("--destino", default="10.50.0.0/21")
    ap.add_argument("--gateway", default="10.50.0.1")
    ap.add_argument("--sip-novo", help="novo host do servidor SIP (a porta atual e mantida)")
    ap.add_argument("--reservados", nargs="*", default=[], help="IPs do destino que nao podem ser usados")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--stop", action="store_true", help="para no primeiro erro")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--backups", default="backups")
    a = ap.parse_args()
    a.reservados = set(a.reservados) | {a.gateway} | ({a.sip_novo} if a.sip_novo else set())

    if a.rollback:
        return rollback(a.rollback, a)
    if a.apply and not ping(a.gateway):
        sys.exit("Gateway %s nao responde: rede nova nao esta pronta." % a.gateway)

    origem, destino = ipaddress.ip_network(a.origem), ipaddress.ip_network(a.destino)
    ts = time.strftime("%Y%m%d-%H%M%S")
    bkpdir = os.path.join(a.backups, "migracao_%s" % ts); os.makedirs(bkpdir, exist_ok=True)
    with open("migracao_%s.csv" % ts, "w", newline="") as fh:
        rel = csv.DictWriter(fh, ["ramal", "ip_atual", "ip_novo", "resultado", "detalhe"]); rel.writeheader()
        for row in csv.reader(open(a.alvos)):
            if len(row) < 2 or not row[0].strip().isdigit():
                continue
            ok = migrar(row[0].strip(), row[1].strip(), a, origem, destino, bkpdir, rel); fh.flush()
            if a.apply and a.stop and not ok:
                print("Parado em %s (--stop)" % row[0]); break
    print("Relatorio: migracao_%s.csv  |  backups: %s" % (ts, bkpdir))


if __name__ == "__main__":
    main()
