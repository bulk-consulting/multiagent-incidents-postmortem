# Sistema de alertas (demonstração)

Aplicação separada que faz o papel da ferramenta de monitoramento e envia alertas de exemplo ao Incident Copilot.
É uma simulação: **não há conexão com o PagerDuty**.

Com a API do Incident Copilot ligada, na raiz do repositório:

```bash
python -m uvicorn alert_system.app:app --port 8100
```

Abra http://localhost:8100. Os alertas estão em `alerts.py`; o endereço da API pode ser trocado com `COPILOT_URL`.
O estado dos envios fica em memória e é apagado ao reiniciar.
