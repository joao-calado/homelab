# 6. Primeira aplicação (versão básica)

Este capítulo implanta uma aplicação web simples (Nginx) com 2 réplicas, exposta internamente via Service e externamente via Ingress. A versão básica não possui cabeçalhos anti‑cache – isso será adicionado no próximo passo.

O manifesto utilizado cria:
- **Deployment** `balanceamento-pods` com 2 réplicas da imagem `nginx:alpine`.
- **Service** `balanceamento-pods` do tipo ClusterIP (porta 80).
- **Ingress** `balanceamento-pods` para o host `balanceamento-pods.192.168.1.200.nip.io`.

> **Nota:** Substitua `192.168.1.200` pelo IP do seu notebook, caso seja diferente.

---

## 6.1. Criar o arquivo de manifesto básico

1. Comando para criar o arquivo (dentro do diretório `manifests/balanceamento-pods/` do repositório):

```sh
mkdir -p manifests/balanceamento-pods
nano manifests/balanceamento-pods/app-basic.yaml
```

2. Conteúdo do arquivo `manifests/balanceamento-pods/app-basic.yaml`:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: balanceamento-pods
spec:
  replicas: 2
  selector:
    matchLabels:
      app: balanceamento-pods
  template:
    metadata:
      labels:
        app: balanceamento-pods
    spec:
      containers:
      - name: nginx
        image: nginx:alpine
        ports:
        - containerPort: 80
---
apiVersion: v1
kind: Service
metadata:
  name: balanceamento-pods
spec:
  selector:
    app: balanceamento-pods
  ports:
    - protocol: TCP
      port: 80
      targetPort: 80
---
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: balanceamento-pods
spec:
  rules:
  - host: balanceamento-pods.192.168.1.200.nip.io
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: balanceamento-pods
            port:
              number: 80
```

3. Descrição do manifesto:

```text
Deployment: Cria 2 réplicas do nginx:alpine, cada uma escutando na porta 80.
Service: Expõe as réplicas internamente no cluster através do selector app=balanceamento-pods.
Ingress: Configura o controlador Traefik (já presente no K3s) para rotear requisições HTTP para o Service. O domínio nip.io resolve para o IP fornecido (192.168.1.200), tornando dispensável a configuração de DNS.
```

---

## 6.2. Aplicar o manifesto no cluster

1. Comando:

```sh
kubectl apply -f manifests/balanceamento-pods/app-basic.yaml
```

2. Descrição:

```text
Cria ou atualiza os recursos definidos no arquivo YAML. O Kubernetes iniciará os pods, o Service e o Ingress.
```

---

## 6.3. Verificar os recursos criados

1. Ver todos os recursos (Deployment, Service, Ingress):

```sh
kubectl get deploy,svc,ingress -o wide
```

2. Saída:
![alt text](../assets/06-primeira-aplicacao/saida-recursos.png)

3. Ver os pods em execução:

```sh
kubectl get pods -l app=balanceamento-pods
```

4. Saída:
![alt text](../assets/06-primeira-aplicacao/saida-pods.png)

---

## 6.4. Testar a aplicação internamente (via Service)

1. Executar um pod temporário com `curl` e acessar o Service pelo nome:

```sh
kubectl run -it --rm test-nginx --image=curlimages/curl --restart=Never -- curl -s http://balanceamento-pods.default.svc.cluster.local
```

2. Descrição:

```text
O pod temporário fará uma requisição HTTP ao Service balanceamento-pods no namespace default. A resposta será a página padrão do Nginx (não mostra o nome do pod). Repita o comando várias vezes para perceber o balanceamento (embora o conteúdo seja idêntico).
```

---

## 6.5. Testar a aplicação externamente (via Ingress)

1. No próprio notebook ou em qualquer máquina da mesma rede:

```sh
curl -v http://balanceamento-pods.192.168.1.200.nip.io
```

2. Descrição:

```text
O Ingress roteará a requisição para o Service balanceamento-pods, que por sua vez encaminhará para um dos pods. A resposta será a página padrão do Nginx. O cabeçalho de resposta não inclui o nome do pod (isso será adicionado no próximo passo).
```

3. Saída:
![alt text](../assets/06-primeira-aplicacao/saida-curl.png)

---

## 6.6. Acessar pelo navegador

Abra o navegador e acesse `http://balanceamento-pods.192.168.1.200.nip.io`. Atualize a página várias vezes. Devido ao keep‑alive (HTTP persistente), o navegador pode mostrar sempre o mesmo conteúdo, não evidenciando o balanceamento. O próximo passo resolve essa limitação com cabeçalhos anti‑cache e a inclusão do nome do pod na resposta.

![alt text](../assets/06-primeira-aplicacao/saida-navegador.png)

---

## Observação

```text
O manifesto básico não inclui recursos de CPU/memória nem variáveis de ambiente. Para um ambiente de aprendizado, isso é suficiente. Nos passos seguintes, adicionaremos limites de recursos e a lógica de anti‑cache.
```

---

## ✅ Próximo passo

A aplicação básica está no ar. Agora vamos aprimorá‑la com cabeçalhos anti‑cache e um cabeçalho personalizado mostrando qual pod respondeu:

👉 [07-anti-cache.md](07-anti-cache.md)
