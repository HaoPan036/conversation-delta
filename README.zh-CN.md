# conversation-delta

[English](README.md) · [字段说明与故障恢复](docs/format.md) · [同类工具对照](docs/related.md)

**“我什么时候答应每周都去写生了？”**

翻了两个聊天窗口才发现，提议每周都去的是 AI。你当时说的是「我就这周六去一次」。到了周四，你又在另一个窗口里说「这周六我也不去了」。

用 conversation-delta 记下自己的决定，改主意时再补一句。下次查这件事，第一行就能看到最后怎么定的。再往下看，谁提的建议，你答应了什么，后来又改了哪一句，都有原话可查。

你可以在命令行里直接记，也可以导入自己标注过的对话。工具在本机离线运行，不会自行读取聊天记录。

## 一条命令试用

需要 Python 3.9 或更高版本，带标准库 `sqlite3` 即可。进入项目目录，运行[上面这两段虚构对话](examples/replay.py)。

```sh
python3 examples/replay.py
```

看输出末尾的 `attend`。周一是助手的建议，周二你只答应去一次。周四那句「我也不去了」引用了周二的原话。最后的状态是 `withdrawn`，这周六不去了。

## 自己记一条，下次接着改

想先看看怎么记，可以跑一遍[约时间的例子](examples/record.py)。两个人约好十点见，后来改成十一点，最后取消了。两个示例都用临时数据库，退出时自动清理。

```sh
python3 examples/record.py
```

逐条运行命令。**等出现 `Enter one line >` 再输入一行原话，按回车保存。** 命令会进 shell 历史，请用不含隐私的编号，别把原话写进命令或 `echo` 管道。终端回滚记录和数据库里可能有明文。

1. 在 macOS 或 Linux 终端里建一个私有目录。运行第二条命令，看到提示后输入 **十点见。**

```sh
mkdir -m 700 my-notes
python3 conversation_delta.py --db my-notes/meet.db record meet decision --format text
```

2. 下次打开终端，回到项目目录，沿用同一数据库和问题编号 `meet`。看到提示后输入 **改成十一点。**

```sh
python3 conversation_delta.py --db my-notes/meet.db record meet correction --format text
```

用第一条记录的序号查看更正前后的两句原话。

```sh
python3 conversation_delta.py --db my-notes/meet.db changes --after 1 --format text
```

3. 如果要撤回，运行下面的命令，看到提示后输入 **今天不见了。**

```sh
python3 conversation_delta.py --db my-notes/meet.db record meet withdrawal --format text
```

查看完整时间线。撤回指向改成十一点的那条更正，三句原话都还在。

```sh
python3 conversation_delta.py --db my-notes/meet.db show meet --format text
```

`record` 默认每次生成新会话编号，也可以加 `--session A` 自己命名。原话**只存进 SQLite**，请备份数据库。更正和撤回自动引用该问题下唯一确认的当前表态。遇到 `needs_review` 会停止写入，用 `show` 核对原话。[记录规则与恢复](docs/format.md#recording-your-own-words)

## 试用带标注的文件导入

开头的写生示例用两份 JSONL 文件标明每句话的出处和关系。时间线里，`ash/A/3` 引用了 `birch/B/1`。同一段聊天里还讨论了海报字体，那个问题依然没定。重复导入这两份文件不会新增记录。

## 从两行记录开始自用

在 macOS 或 Linux 的终端里，把[两行模板](examples/starter.jsonl)复制到一个新目录。只需复制一次。

```sh
mkdir -m 700 my-delta && cp examples/starter.jsonl my-delta/desk.jsonl
```

可以直接试跑，也可以在**首次导入前**编辑副本。若已经导入了示例，自用时请换新目录，用新的文件和数据库。

- 每行一个 UTF-8 JSON 对象，不留空行，**末行也以换行符结束**。把 `text` 换成原话，`at` 填原话的 UTC 时间。
- 同一问题跨会话沿用同一个 `question`。同一会话内每条消息的 `id` 都要不同。下面的命令把来源命名为 `desk`，加上首行的会话 `A` 和消息编号 `1`，就得到出处 `desk/A/1`。
- 模板第一行是用户决定 `decision`，第二行是更正 `correction`。改了出处就同步改 `targets`。撤回用 `withdrawal`。如果只有一次决定，导入前删掉第二行即可。
- 逐行核对 `role` 和 `kind`。助手的建议用 `"role":"assistant","kind":"proposal"`，不填 `targets`。作者或来源不明的内容请跳过。

```sh
python3 conversation_delta.py --db my-delta/index.db ingest desk my-delta/desk.jsonl --format text
python3 conversation_delta.py --db my-delta/index.db show meet --format text
```

把 `meet` 换成你的问题编号。忘了编号，可以把 `show meet --format text` 换成 `questions --format text`。时间线按发言时间排列。想看模板第一条记录入库之后发生的变化，运行

```sh
python3 conversation_delta.py --db my-delta/index.db changes --after 1 --format text
```

```text
Cursor 1 -> 2  |  1 new event

meet
  Before  decided  desk/A/1  "Let's meet at ten."
  After   decided  desk/B/1  "Make that eleven."
```

前后都是 `decided`，两句原话说明见面时间从十点改到了十一点。下方还会列出新增记录的时间、角色和引用关系。

## 下次有新记录时

在原文件末尾追加，用同一来源名重跑 `ingest`。已导入的行不要改。`changes` 按入库顺序读新增，迟到的原话也能读到。新库从 0 开始，每个读取方在保存结果后记下自己的 `Cursor`。沿用未修改的两行模板，再运行下面的命令会看到 `0 new events`。

```sh
python3 conversation_delta.py --db my-delta/index.db changes --after 2 --format text
```

所有命令默认输出 JSON。脚本调用时省略 `--format text` 即可。

**判断边界**　只有用户明确的决定、更正、撤回才会改变立场。只有助手建议时仍为 `open`。看到 `needs_review` 时，检查是否有多条表态冲突，引用是否指向同一问题下更早的用户表态。知道作者但不确定属于哪个问题时，用 `"kind":"note","question":null`。工具无法核实标注是否属实。

**隐私**　每人一个数据库，每个导入来源一个只追加的文件。请只用获准处理的材料。输入、数据库和输出可能含明文，注意保管。删除输入文件不会清除已入库的原话。

## 用虚构数据运行测试

```sh
python3 -B -m unittest discover -s tests -v
```

[MIT 许可](LICENSE)
