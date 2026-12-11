# grandstream-grp-automation

Automação de telefones IP **Grandstream GRP26xx** pela API web do próprio aparelho, sem precisar do GDMS nem de provisionamento por TFTP/HTTP.

Nasceu da necessidade de **re-endereçar uma frota de ~450 telefones** de uma rede para outra sem parar a telefonia e sem ir mesa por mesa.

## O que tem aqui

| Arquivo | Função |
|---|---|
| `grp_client.py` | Cliente da API web do GRP: login SHA-256 desafio-resposta, leitura e gravação de P-codes, reboot |
| `migrar_ip.py` | Migração de IP em lote com dry-run, backup por telefone, relatório CSV e rollback |

## Como funciona a API do GRP26xx

Descoberto por engenharia reversa da interface web do telefone:

1. `POST /cgi-bin/access` com `access=sha256(usuario)` devolve um token.
2. `POST /cgi-bin/dologin` com `password=sha256(senha + token)` devolve o `sid`.
3. Leitura: `GET /cgi-bin/api.values.get?request=P8:P9:P10&sid=...`
4. Escrita: `PUT /cgi-bin/config_update?sid=...` com `{"alias":{}, "pvalue":{"9":"10", ...}}`

O header `X-Requested-With: XMLHttpRequest` é obrigatório.

> ⚠️ O telefone **bloqueia o login após ~5 senhas erradas**. Os scripts fazem uma única tentativa por aparelho.

### P-codes de rede

| Campo | P-code |
|---|---|
| Tipo de IP (0 DHCP, 1 estático) | P8 |
| IP (um P-code por octeto) | P9 a P12 |
| Máscara | P13 a P16 |
| Gateway | P17 a P20 |
| DNS 1 | P21 a P24 |
| VLAN (802.1Q) | P51 |
| Servidor SIP da conta 1 | P47 |

O mapa completo P-code -> alias -> faixa de valores fica no próprio telefone em `GET /profile/pvalue.def.rule.json`.

## Migração de IP

O IP novo preserva a posição do host dentro da rede:

```
--origem 192.168.10.0/23  --destino 10.50.0.0/21
192.168.10.25 -> 10.50.0.25
192.168.11.40 -> 10.50.1.40
```

```bash
export GRP_SENHA_MODELO='minhasenha{ramal}'   # ou GRP_SENHA='senha-unica'

# 1) dry-run: loga, lê, salva backup e mostra o que mudaria
python3 migrar_ip.py --alvos alvos.csv --origem 192.168.10.0/23 --destino 10.50.0.0/21 \
    --gateway 10.50.0.1 --sip-novo 10.50.0.2 --reservados 10.50.0.3

# 2) piloto com um telefone, depois lotes pequenos
python3 migrar_ip.py --alvos piloto.csv ... --apply --stop

# 3) se um telefone não voltar
python3 migrar_ip.py --rollback 2001 --apply
```

`alvos.csv`:
```
ramal,ip_atual
2001,192.168.10.25
2002,192.168.11.40
```

### Proteções

- **Dry-run por padrão**: nada é gravado sem `--apply`.
- Recusa `--apply` se o gateway novo não responder (a rede nova precisa estar pronta antes).
- Pula telefones em DHCP, IPs fora da rede de origem e IPs reservados.
- Detecta colisão: não usa um IP novo que já responde ping.
- Backup JSON da configuração de rede de cada telefone antes de gravar.
- Confere a gravação lendo de volta antes de reiniciar.
- Relatório CSV com o resultado por ramal.

## Lições aprendidas

- **Migração de rede não é só mudar configuração**: o telefone é gerenciado pela mesma rede que vai ser trocada. A rede precisa estar em dual-stack (rede antiga e nova na mesma VLAN) antes de mexer no primeiro aparelho.
- **Troque também o servidor SIP**: se o telefone continuar apontando para o IP antigo do PBX, ele perde o registro quando a rede antiga for desligada.
- **chan_sip com `nat=yes`**: inclua a rede nova em `localnet`, senão o Asterisk anuncia o `externip` no SDP e a chamada fica sem áudio.
