# Site Trace

[打开示例报告 · Explore the report](https://321565.github.io/site-trace/) · [中文](#中文) · [English](#english)

电脑上好好的图片，怎么一上线就没了？  
The image was there on your laptop. Why did it disappear when you published the site?

## 中文

文件叫 `Cover.svg`，页面里写的却是 `cover.svg`。电脑上可能没看出区别，到了区分大小写的服务器上，就差这一个字母。

Site Trace 会在发布前检查你准备上传的文件夹。打开报告，点一下出问题的链接，就能看到该回哪个文件、哪一行去改。

![第 9 行的链接写成了 checkin，目标页面里的标题用的是 check-in](preview-zh.jpg)

**想看看效果？** [打开示例报告](https://321565.github.io/site-trace/)，点右上角「中文」。这是一个虚构的海边旅行指南的检查结果。试着点第 9 行，看看为什么页面能打开，却跳不到「入住」这一节。

### 检查自己的网站

需要 Python 3.10 或更新版本。在 GitHub 点 **Code → Download ZIP**，解压后把 `site_trace.py` 和 `index.html` 放在一起，不用装其他包。下面假设你准备上传的成品目录叫 `dist`。

```sh
python site_trace.py dist --html report.html
```

打开刚生成的 `report.html`。改完网页，再跑一次，换个文件名保存报告，方便前后对照。工具不会改动网站文件，也不会覆盖旧报告。

如果网站放在 `/coast/` 这样的子目录里，把这一点告诉它。

```sh
python site_trace.py dist --mount /coast/ --html second-check.html
```

比如 `/map.html` 会去域名根目录找地图，而你可能想去 `/coast/map.html`。站点外的链接也可能是故意这样写的，先看目标再改。

有文件没读到时，报告会单列出来。请把报告放在发布目录外面，里面有文件名、路径和页内锚点。工具只读本地 HTML，不能确认外部网址、服务器重写规则或脚本生成的内容是否正常。

## English

Your HTML says `cover.svg`. The image on disk is `Cover.svg`. On a case-sensitive host, that one letter can break your homepage.

Point Site Trace at the folder you plan to publish. It reads the HTML, compares links with the actual filenames and checks that links to sections still land on a heading or another named target.

![The report points to line 7 and highlights the capital C in Cover.svg](preview.jpg)

### Try the example

[Open the sample report](https://321565.github.io/site-trace/) for a fictional seaside guide. Pick line 9. The destination exists, but the page calls the section `check-in` and the link says `checkin`. To view it offline, open `index.html` from the extracted ZIP.

### Check a build

Use Python 3.10 or later. No dependencies. For HTML output, keep `index.html` beside `site_trace.py`. The command line and JSON output work with the Python file alone.

```sh
python site_trace.py dist
python site_trace.py dist --mount /coast/ --html review.html
python site_trace.py dist --mount /coast/ --json
```

- Use the **built folder**, such as `dist` or `public`, after the build finishes. Keep it still while the check runs.
- Use `--mount` for a project published below the domain root. A link to `/map.html` leaves `/coast/`. Sometimes that's intentional.
- Save the report **outside the site**, under a new name. It works offline. File paths and fragments can be private, so review them before sharing.
- A suggested path or section is a clue. Check the destination before replacing anything. Line numbers refer to the start of the HTML tag.

### What gets checked

Local links, stylesheets, scripts, images, common media attributes, simple `srcset` lists and HTML fragment targets. The checker uses the first `base href` and looks for `index.html` or `index.htm` in directories. It compares paths without the query string. Ambiguous paths such as repeated slashes are flagged for review.

It doesn't fetch URLs or execute the site. Absolute URLs with a scheme and protocol-relative URLs are skipped, even on the same domain. It doesn't parse CSS, run client-side routing, check server redirects or guarantee that a file contains the right image. Static checks work best on ordinary UTF-8 HTML.

Symbolic links, hard-linked files and special files are reported as gaps. Limits are 8 MiB per HTML file, 96 MiB of HTML in total, 100,000 entries, 64 directory levels and 150,000 references. A partial report can contain useful findings.

| Exit | Meaning |
| --- | --- |
| 0 | No issues within scope, or the built-in demo ran successfully |
| 1 | One or more links need a look |
| 2 | Incomplete check, invalid input or output error |

```sh
python site_trace.py --demo --html example.html
python -B -m unittest -v
```

The demo creates a temporary site and runs the same checker. The tests compare its results with the bundled report and check that a repaired site passes.

Personal project built with AI assistance. The screenshots use the example site.
