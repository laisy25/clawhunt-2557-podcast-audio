# 验收 4：代码中无硬编码密钥 / endpoint（grep 结果，PR 附件）

- 扫描范围：`app/`、`migrations/`（服务端应用源码与数据库迁移）
- 工具：ripgrep 15.2.0（PCRE2），工作目录为仓库根
- 约定：退出码 1 = 该模式无命中；本页四条命令合计命中 **0**

```console
$ rg -n "AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}" app migrations
(无输出)
$ echo $?
1

$ rg -n "https?://" app migrations
(无输出)
$ echo $?
1

$ rg -n -i "(secret|access)[_-]?key\s*[:=]\s*['\"][^'\"]{8,}" app migrations
(无输出)
$ echo $?
1

$ rg -n -- "-----BEGIN [A-Z ]*PRIVATE KEY-----" app migrations
(无输出)
$ echo $?
1
```

## 配套：空环境启动必须失败（证明没有内置默认凭据）

```console
$ python -c "from app.config import Settings; Settings.from_env({})"
app.config.ConfigurationError: 缺少必需环境变量: DATABASE_URL, S3_ENDPOINT_URL,
S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY
# 退出码 1
```

## 自动化回归

同一组规则已固化为用例，随 CI 每次执行：

```bash
python -m pytest tests/test_secrets.py -v
```

覆盖：AKIA/ASIA 凭据字面量、源码里的 http(s) endpoint、`secret/access_key` 赋值、
PEM 私钥、`Settings` 必需项无默认值、`.env.example` 只含占位符、
`docker-compose.yml` 的密钥只从环境变量注入。
