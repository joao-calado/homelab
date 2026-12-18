# 13. Teste de PVC e upload com a aplicação anexa-txt

Este capítulo cria uma aplicação Python simples, chamada **anexa-txt**, para testar na prática um **PersistentVolumeClaim (PVC)** no K3s. A aplicação mostra qual pod e nó responderam, permite enviar e listar arquivos `.txt` e mantém os arquivos em um volume persistente montado em `/data`.

A aplicação de balanceamento (`balanceamento-pods`, capítulos 6 e 7) continua existindo separadamente e não é alterada por este capítulo.

---

## 13.1. Estrutura dos arquivos

```text
homelab/
├── argocd/
│   └── applications/
│       └── anexa-txt-argocd-application.yaml
└── manifests/
    └── anexa-txt/
        ├── app.yaml              # PVC + Deployment + Service + Ingress
        ├── kustomization.yaml    # gera o ConfigMap a partir do server.py
        └── server.py             # aplicação Python (somente biblioteca padrão)
```

A Application do Argo CD aponta para `manifests/anexa-txt`:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: anexa-txt-argocd-application
  namespace: argocd
  finalizers:
    - resources-finalizer.argocd.argoproj.io
spec:
  project: homelab
  source:
    repoURL: https://github.com/joao-calado/homelab.git
    targetRevision: main
    path: manifests/anexa-txt
  destination:
    server: https://kubernetes.default.svc
    namespace: anexa-txt
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
      allowEmpty: false
    syncOptions:
      - CreateNamespace=true
      - ServerSideApply=true
    retry:
      limit: 5
      backoff:
        duration: 5s
        factor: 2
        maxDuration: 3m
```

O `AppProject` `homelab` já permite este repositório e o namespace `anexa-txt`, então não é necessário alterá-lo.

---

## 13.2. Rotular o worker

Os dois pods da `anexa-txt` serão fixados no nó que representa o segundo notebook (worker `192.168.1.205`). Para isso, o nó precisa de um label:

```sh
kubectl get nodes -o wide
# identifique o NAME do nó cujo INTERNAL-IP é 192.168.1.205

kubectl label node <nome-do-worker> homelab/storage=local --overwrite
```

O Deployment usa:

```yaml
nodeSelector:
  homelab/storage: local
```

Se o label não existir, os pods ficam `Pending` com evento `didn't match Pod's node affinity/selector`.

Para descobrir o nome do worker pelo IP:

```sh
WORKER=$(kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.addresses[?(@.type=="InternalIP")].address}{"\n"}{end}' | awk '$2=="192.168.1.205"{print $1}')
kubectl label node "$WORKER" homelab/storage=local --overwrite
```

---

## 13.3. O PVC e o provisionamento automático

O PVC fica em `manifests/anexa-txt/app.yaml`:

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: anexa-txt-data
  namespace: anexa-txt
spec:
  accessModes:
    - ReadWriteOnce
  storageClassName: local-path
  resources:
    requests:
      storage: 1Gi
```

Explicação campo a campo:

- **`namespace: anexa-txt`**: o PVC precisa estar no mesmo namespace do Deployment que o utiliza.
- **`accessModes: [ReadWriteOnce]`**: o volume pode ser montado em leitura/escrita por **um nó**. Vários pods no **mesmo nó** podem montar o mesmo PVC — é o caso dos dois pods no worker.
- **`storageClassName: local-path`**: usa a StorageClass padrão do K3s. O provisionador `rancher.io/local-path` cria o volume automaticamente no disco do nó.
- **`resources.requests.storage: 1Gi`**: tamanho solicitado. O `local-path` cria um diretório local e não aplica uma cota rígida; o valor serve como declaração de capacidade para o agendamento.
- **`metadata.name: anexa-txt-data`**: é o nome referenciado em `claimName` no Deployment (`anexa-txt-data`).

### Você não cria o PV manualmente

No K3s a StorageClass `local-path` já existe:

```sh
kubectl get storageclass
```

Saída esperada, parecida com:

```text
NAME                   PROVISIONER             RECLAIMPOLICY   VOLUMEBINDINGMODE      ALLOWVOLUMEEXPANSION
local-path (default)   rancher.io/local-path   Delete          WaitForFirstConsumer   false
```

O fluxo é:

1. O Argo CD aplica o PVC.
2. O PVC fica `Pending` porque o `local-path` usa `WaitForFirstConsumer`: ele espera um pod usar o volume. Isso é normal.
3. O Deployment cria os pods no worker, por causa do `nodeSelector`.
4. O provisionador cria um diretório no disco do worker, normalmente em `/var/lib/rancher/k3s/storage/`.
5. O provisionador cria automaticamente um `PersistentVolume` com `nodeAffinity` para o worker.
6. O PVC passa para `Bound`.
7. O volume é montado em `/data` nos dois pods.

Para acompanhar:

```sh
kubectl get pvc -n anexa-txt
kubectl describe pvc anexa-txt-data -n anexa-txt
kubectl get pv
# o PV terá nome parecido com pvc-<uuid> e nodeAffinity para o worker
```

A política de reclamação (`RECLAIMPOLICY`) é `Delete`: ao apagar o PVC, o PV e o diretório local são removidos. O PVC não replica dados entre nós e não funciona como `ReadWriteMany`.

---

## 13.4. ConfigMap gerado pelo Kustomize

O `manifests/anexa-txt/kustomization.yaml` contém:

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization

namespace: anexa-txt

resources:
  - app.yaml

configMapGenerator:
  - name: anexa-txt-script
    files:
      - server.py
```

O Kustomize:

1. Lê o `server.py`.
2. Gera um `ConfigMap` com a chave `server.py`.
3. Adiciona um hash ao nome do ConfigMap (ex.: `anexa-txt-script-8tt2bdk5g2`).
4. Atualiza automaticamente a referência no Deployment.

O Deployment referencia o nome sem hash (`configMapGenerator` faz a substituição):

```yaml
volumes:
  - name: app
    configMap:
      name: anexa-txt-script
```

Assim, quando o `server.py` mudar, o hash muda, o Deployment muda e o Kubernetes faz o rollout dos pods automaticamente. Não é necessário `kubectl rollout restart` manual. Para visualizar o resultado antes do commit:

```sh
kubectl kustomize manifests/anexa-txt
```

---

## 13.5. Como a aplicação funciona

A imagem é `python:3.12-alpine` e o script usa apenas a biblioteca padrão do Python (sem `pip`, Flask ou build de imagem).

O ConfigMap é montado em `/app` (somente leitura) e o PVC em `/data`. A aplicação inicia com:

```sh
python /app/server.py
```

Variáveis de ambiente relevantes:

| Variável | Valor | Uso |
|---|---|---|
| `POD_NAME` | `metadata.name` | mostrado na tela e no header `X-Pod-Name` |
| `NODE_NAME` | `spec.nodeName` | mostrado na tela e no header `X-Node-Name` |
| `DATA_DIR` | `/data` | diretório do PVC |
| `MAX_FILE_BYTES` | `1048576` | limite de 1 MiB por arquivo |
| `MAX_BODY_BYTES` | `5242880` | limite de 5 MiB por requisição |

Rotas:

| Rota | Função |
|---|---|
| `GET /` | HTML com pod, nó, lista de `.txt` e formulários |
| `POST /upload` | recebe `multipart/form-data` no campo `file`, valida `.txt` e salva em `/data` |
| `POST /teste` | cria `teste-<pod>.txt` com pod, nó e data/hora UTC |
| `GET /files/<nome>` | exibe o conteúdo do arquivo como `text/plain` |
| `GET /healthz` | retorna `200 ok` para as probes |

Cabeçalhos adicionados em todas as respostas:

- `X-Pod-Name`
- `X-Node-Name`
- `Cache-Control: no-store`

Validações e segurança básica:

- aceita apenas arquivos `.txt`;
- remove caminhos e bloqueia `..`, `/` e `\`;
- limita tamanho por arquivo e por requisição;
- grava de forma atômica (`mkstemp` + `os.replace`);
- não possui autenticação — use apenas na rede local.

Detalhes do Deployment:

- 2 réplicas;
- `nodeSelector: homelab/storage=local`;
- porta `8080` no container; Service na porta `80` apontando para `http`;
- Ingress no host `anexa-txt.192.168.1.200.nip.io` (o Ingress aponta para o IP do master, onde o Traefik atende; os pods ficam no worker);
- readiness probe em `/healthz` a cada 10s e liveness probe a cada 20s;
- requests: `50m` CPU / `64Mi` memória; limits: `200m` CPU / `256Mi` memória.

---

## 13.6. Validar no cluster

Depois do commit/push, aguarde o Argo CD sincronizar e execute:

```sh
kubectl get applications -n argocd
kubectl get all,pvc -n anexa-txt -o wide
kubectl get pvc anexa-txt-data -n anexa-txt
kubectl get pv
kubectl get pods -n anexa-txt -o wide
```

Esperado:

- Application `anexa-txt-argocd-application` `Synced` e `Healthy`;
- namespace `anexa-txt` criado;
- 2 pods `Running` no worker (`192.168.1.205`);
- PVC `anexa-txt-data` em `Bound`;
- PV criado automaticamente com `nodeAffinity` para o worker.

Se o PVC ainda estiver `Pending`, confira se os pods já foram agendados; antes do primeiro pod isso é normal.

Acesse no navegador:

```text
http://anexa-txt.192.168.1.200.nip.io
```

Headers de verificação:

```sh
curl -sI http://anexa-txt.192.168.1.200.nip.io | grep -i x-
```

Para ver a alternância entre os pods:

```sh
for i in $(seq 1 10); do
  curl -s http://anexa-txt.192.168.1.200.nip.io | grep -o 'Pod: [^<]*'
done
```

---

## 13.7. Testar upload, listagem e persistência

### 13.7.1. Pela interface

1. Abra `http://anexa-txt.192.168.1.200.nip.io`.
2. Confira o **Pod** e o **Nó** mostrados no topo (o nó deve ser o worker).
3. Clique em **Criar arquivo de teste deste pod**.
4. Atualize a página até ser atendido pelo outro pod (o nome do pod no topo muda). O arquivo criado pelo primeiro pod deve aparecer na lista do segundo.
5. Envie um arquivo `.txt` pelo formulário e clique no nome dele para visualizar o conteúdo.
6. Repita o acesso em outra aba/janela para ver outro pod respondendo.

O carregamento do navegador pode manter a mesma conexão; use recarga forçada (`Ctrl+F5`) ou o loop `curl` acima para alternar rapidamente.

### 13.7.2. Pela linha de comando

Criar o arquivo de teste via API:

```sh
curl -i -X POST http://anexa-txt.192.168.1.200.nip.io/teste
```

Enviar um arquivo local:

```sh
printf 'teste de upload\n' > /tmp/upload.txt
curl -i -F "file=@/tmp/upload.txt" http://anexa-txt.192.168.1.200.nip.io/upload
```

Listar os arquivos dentro dos pods:

```sh
POD=$(kubectl get pods -n anexa-txt -l app=anexa-txt -o jsonpath='{.items[0].metadata.name}')
kubectl exec -n anexa-txt "$POD" -- ls -l /data
```

### 13.7.3. Persistência após recriar os pods

Os arquivos ficam no PVC, não no sistema de arquivos descartável do container. Para provar:

```sh
kubectl delete pods -l app=anexa-txt -n anexa-txt
kubectl rollout status deployment/anexa-txt -n anexa-txt
kubectl get pods -n anexa-txt -o wide

POD=$(kubectl get pods -n anexa-txt -l app=anexa-txt -o jsonpath='{.items[0].metadata.name}')
kubectl exec -n anexa-txt "$POD" -- ls -l /data
```

Os mesmos arquivos devem continuar em `/data`. O conteúdo também continua acessível pela página e por `GET /files/<nome>`.

---

## 13.8. Diagnóstico rápido

| Sintoma | Verificação |
|---|---|
| Pods `Pending` | `kubectl describe pod -n anexa-txt <pod>`; o worker tem o label `homelab/storage=local`? |
| `FailedScheduling` por node affinity | Confira o label no worker e o `nodeSelector` do Deployment. |
| PVC `Pending` com pods rodando | `kubectl describe pvc anexa-txt-data -n anexa-txt`; veja eventos do `local-path-provisioner` em `kube-system`. |
| `FailedMount` ou node affinity no PV | Veja `kubectl get pv -o yaml`; o PV precisa ter `nodeAffinity` para o worker. |
| PVC não aparece | Verifique se a Application está `Synced` e se o namespace é `anexa-txt`. |
| Upload retorna 413 | Aumente `MAX_FILE_BYTES` e/ou `MAX_BODY_BYTES` no `Deployment` e faça commit. |
| Upload retorna 400 | O arquivo precisa ter extensão `.txt` e ser enviado no campo `file`. |
| Código antigo nos pods | Verifique se o Kustomize gerou novo hash (`kubectl kustomize manifests/anexa-txt`) e se a Application sincronizou. |
| `Permission denied` em `/data` | O container usa o usuário root da imagem Python; se você alterar o `securityContext`, adicione um `initContainer` para ajustar o dono do diretório. |
| Só um pod responde | Use o loop `curl`; o navegador pode manter keep-alive. |
| Arquivo não aparece em outro pod | Os dois pods precisam estar no mesmo nó (worker) e usando o mesmo PVC `anexa-txt-data`. |

---

## 13.9. Limitações e próximos passos

- O `local-path` é um volume local ao nó do worker: não replica dados e não funciona como `ReadWriteMany` entre nós diferentes.
- Apagar o PVC remove o PV e os dados. Como o Argo CD está com `prune: true`, remover o PVC do Git também apaga os dados.
- Para compartilhar arquivos entre nós diferentes, as alternativas são:
  - um PVC `ReadWriteMany` com NFS/Longhorn;
  - um serviço de objetos compatível com S3 (RustFS/MinIO), onde a aplicação passa a usar a API S3 em vez de abrir arquivos em `/data`.
- Postgres e RustFS ficam para os próximos passos; esta aplicação é apenas um teste de PVC com upload e listagem.

Se quiser descartar os dados manualmente durante o laboratório, remova o PVC do Git (ou apague a Application). Um `kubectl delete pvc` isolado será revertido pelo Argo CD enquanto o PVC continuar no manifesto.
