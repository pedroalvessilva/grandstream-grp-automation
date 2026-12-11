#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cliente minimo da API web dos telefones Grandstream GRP26xx (firmware 1.0.x).

Login por desafio-resposta SHA-256:
  1. POST /cgi-bin/access   access=sha256(usuario)        -> token
  2. POST /cgi-bin/dologin  password=sha256(senha + token) -> sid
Leitura:  GET /cgi-bin/api.values.get?request=P1:P2:...&sid=...
Escrita:  PUT /cgi-bin/config_update?sid=...  {"alias":{}, "pvalue":{"9":"10", ...}}

ATENCAO: o telefone bloqueia o login apos ~5 senhas erradas. Faca 1 tentativa por aparelho.
"""
import hashlib, json, ssl, urllib.parse, urllib.request, http.cookiejar

sha256 = lambda s: hashlib.sha256(s.encode()).hexdigest()

# P-codes de rede (cada octeto e um P-code separado)
P_TIPO_IP = "P8"                       # 0=DHCP 1=estatico 2=PPPoE
P_IP      = ["P9", "P10", "P11", "P12"]
P_MASCARA = ["P13", "P14", "P15", "P16"]
P_GATEWAY = ["P17", "P18", "P19", "P20"]
P_DNS1    = ["P21", "P22", "P23", "P24"]
P_VLAN    = "P51"
P_SIP     = "P47"                      # servidor SIP da conta 1 (host[:porta])


def octetos(body, codes):
    return ".".join(body.get(c, "?") for c in codes)


def set_octetos(pmap, codes, ip):
    for c, o in zip(codes, ip.split(".")):
        pmap[c[1:]] = o


class GrpPhone:
    def __init__(self, ip, usuario="admin", timeout=15):
        self.ip, self.usuario, self.timeout = ip, usuario, timeout
        self.base = "http://%s/cgi-bin" % ip
        self.op = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        self.h = {"X-Requested-With": "XMLHttpRequest", "Referer": "http://%s/" % ip}
        self.sid = None

    def _post(self, path, campos):
        r = urllib.request.Request(self.base + path, urllib.parse.urlencode(campos).encode(),
                                   dict(self.h, **{"Content-Type": "application/x-www-form-urlencoded"}))
        return self.op.open(r, timeout=self.timeout).read().decode("utf-8", "replace")

    def login(self, senha):
        """Uma tentativa so. Retorna (ok, detalhe)."""
        token = json.loads(self._post("/access", {"access": sha256(self.usuario)})).get("body", "")
        resp = json.loads(self._post("/dologin", {"username": self.usuario,
                                                  "password": sha256(senha + token)}))
        if resp.get("response") != "success":
            return False, resp.get("body")
        self.sid = resp["body"]["sid"]
        return True, None

    def ler(self, codes):
        q = urllib.parse.urlencode({"request": ":".join(codes), "sid": self.sid})
        r = urllib.request.Request(self.base + "/api.values.get?" + q, headers=self.h)
        return json.loads(self.op.open(r, timeout=self.timeout).read().decode()).get("body", {})

    def gravar(self, pmap):
        body = json.dumps({"alias": {}, "pvalue": pmap}).encode()
        r = urllib.request.Request(self.base + "/config_update?sid=" + urllib.parse.quote(self.sid),
                                   data=body, method="PUT",
                                   headers=dict(self.h, **{"Content-Type": "application/json"}))
        return self.op.open(r, timeout=self.timeout + 5).read().decode("utf-8", "replace")

    def reiniciar(self):
        try:
            return self._post("/api-sys_operation", {"request": "REBOOT", "sid": self.sid})
        except Exception as e:  # o telefone costuma cair antes de responder
            return "reboot enviado (%s)" % e
