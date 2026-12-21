# Buck 工况 C 的器件故障实验

这个实验在同一组非理想 Buck 参数下逐次注入电感、电容、MOSFET、驱动和续流二极管故障。17 个模型包括 F01–F13、C01 电容量突降、C02 电容 ESR 突增，以及 H00 健康状态和 T01 负载突增两个对照。C01、C02 是运行中突然改变参数的标定场景，和「参数退化监测」中的 M01、M02 分开记录。在网页上诊断时，输入待测 CSV 和独立健康参考 CSV，两者都要映射时间、绕组电流、输出端电压和实际 T1 门极。

## 用已有波形测试网页

在本目录运行以下命令解压三条原生 PLECS 记录。Python 自带 gzip，解压这三份样本无需 PLECS。

```sh
python -m gzip -d samples/healthy_C.csv.gz samples/Run_1a95006e7b.csv.gz samples/Run_1f7974f0ac.csv.gz
```

将解压的 `Run_*.csv` 上传到 Buck 网页，将右栏切换到「波形与辨识结果对比」，选择「突发故障诊断」，在底部展开「器件故障检测」并选择 `healthy_C.csv` 作为参考。确认两份记录都将四列映射为 `time`（s）、`iL`（A）、`vo`（V）、`pwm`（0/1），然后点「对比波形并检测故障」。

| 记录 | 模型操作 | 原始 CSV SHA-256 |
|---|---|---|
| [healthy_C.csv.gz](samples/healthy_C.csv.gz) | H00 健康状态，独立健康参考 | `cd0ad1a35023faaaf35c588bcb3e3eb1b53d15206efa1a63ee5d939baba5afab` |
| [Run_1a95006e7b.csv.gz](samples/Run_1a95006e7b.csv.gz) | F09 MOSFET 漏源短路，403 µs 将漏源两端经 0.05 Ω 旁路 | `4cefca33414bb34a02fa51c197c87898c39508ac0f8d0f27067aadbe7d9e900e` |
| [Run_1f7974f0ac.csv.gz](samples/Run_1f7974f0ac.csv.gz) | F08 MOSFET 无法导通，403 µs 将主通道串入 100 kΩ，保留体二极管 | `46168945cba524209c90bab27d420c49a99f8d4e2d23d3978b55dee6295ef524` |

## 打开或重新生成 17 个 PLECS 模型

可以直接在 PLECS 中打开[模型目录](models/)的文件。[模型接线、注入强度与等效边界](模型接线与等效边界.md)逐项链接到可运行的原理图。如需从同一工况 C 模板重新生成或核对模型，在仓库 Python 虚拟环境中进入本目录并执行以下命令。

```sh
python passive_models.py
python switch_models.py
```

程序读取[工况 C 基准](source/Buck_PANN_Transfer_C_MeasuredPWM.plecs)，逐个与现有模型核对，缺少的文件会生成，已人工修改的文件会保留并报错。各模型使用相同的 28 V、100 kHz、6 Ω、82 µH、470 µF 基准和 2 ns 内部步长，默认仿真到 800 µs。

## 复跑标定和两批盲测

使用已安装仓库依赖的 Python 环境及具有可用许可证的 PLECS Standalone。本例在 PLECS 4.9 上验证。启动 PLECS，在首选项启用本机 XML-RPC 并使用端口 1080。保持 PLECS 开启，在本目录执行：

```sh
python batch_plecs.py --all
python batch_plecs.py --all --verify
python calibrate.py case_key.json calibration_library.json
python verify_blind.py predict
python verify_blind.py report
```

批处理生成一份独立参考，再为每个模型生成两份标定和两份盲测，共 69 份 CSV。每次原生仿真有 400,001 个采样点；导出保留固定的 100 ns 网格、启动、实际门极边沿和共同事件时间窗。索引记录各份 CSV 的模型、导出器、时刻设置及 SHA-256。再次运行会核对已有证据，配置或原始文件变化会报错。

两组标定在 343 µs 和 463 µs 注入，F08「MOSFET 无法导通」的早期标定改在 344 µs，以避开 343 µs 的原生求解器过零失败。两组盲测分别使用 403 µs 和 428 µs。预测使用当前后端随附的 [工况 C 特征库](../../backend/assets/buck_fault_signatures.json)，先对匿名文件推断，报告阶段才读取[答案表](case_key.json)对照。重新标定的候选库单独保存为 `calibration_library.json`，可与应用使用的库核对。结果写入本目录的 `实验结果.md`，包含逐项检测状态、起点和候选。

## 如何复核容易混淆的候选

[配对波形判别](../../backend/fault_discrimination.py)沿用原特征库。事件前至少需要 12 个周期，事件后至少需要 20 个周期，采样间隔不超过开关周期的 1/30。健康参考 A 与待测波形 B 应来自相同的启动条件、负载和器件参数。健康电流超出原范围时，额外检查健康波形的端口拟合与高低电平电流斜率。频率、电压和占空比仍有限制。

| 候选 | 物理依据 | 接口中的核对字段 |
| --- | --- | --- |
| F01、T01、C01 | 比较等效电导与容量。电导上升时，比较初始压降与等效外接负载阶跃的预期压降。漏电支路位于 ESR 内侧时，初始压降较小。 | `port_g_change`、`port_c_ratio`、`voltage_step_ratio` |
| C02 | 早期和末段均出现串联阻抗上升，同时检查等效容量与电导。 | `port_r_ratio`、`port_c_ratio`、`port_g_change` |
| F03、F04 | 从健康启动波形拟合负载，比较平台斜率比和整周期纹波比与负载的接近程度，统计高阻特征出现后连续回落的次数。 | `reference_load_ohm`、`open_cycle_fraction`、`recovered_episodes` |
| F07、F06 | 检查两个时间窗的导通斜率衰减及 PWM 与电流基波的同相分量变化。 | `slope_contrast_ratio`、`on_slope_decay_delta`、`late_on_slope_decay_delta`、`in_phase_delta` |
| F11、F08 | 检查 PWM 对电流斜率的影响、低电平下降斜率和电流残留。F11 的电流均值符号随短路阻抗变化。 | `slope_contrast_ratio`、`off_slope_normalized`、`current_activity_ratio` |

物理证据支持候选集合中的唯一一项时收窄多候选。闭环调整可能改变脉冲位置，因此还会检查平均占空比。若初选仅涉及电感量、匝间短路、电容参数、漏电或负载，允许复核初选外的 T01、F06 和 F07。T01 的模板距离须在库上限的 60% 内。F06 和 F07 须在原库距离上限内，同时满足两个窗口的斜率增益与衰减一致、基波同相分量支持、端口拟合未显示明显负载或电容变化。结果会标明 `secondary_template_check`。证据冲突、激励不足或采样过疏时保留原结果。端口拟合值用于比较两份 CSV，在其他接线、控制方式和实测硬件上需另行验证。F12 与 F13 仍共同保留。

### 两组易混淆候选的判据

F03 的持续开路要求两个电压电流比同时接近估计负载且纹波高的周期超过 90%，观察期间没有有效的低纹波恢复。F04 要求两次完整的高阻和回落，每个状态持续至少三个周期。严重电压跌落、电流激励不足或缺失的斜率均不能作为恢复证据。局部回落仅描述电容支路特征。配对诊断从参考启动阶段的 32 个周期估算负载，拟合不可用时保留原候选。

F06 和 F07 比较检出后第 2–10 和 11–19 个周期的 PWM 高低电平电流斜率。计算基波相位时按实际门极上升沿划分完整周期，去除周期内的线性电流漂移。同相分量是相位差的余弦，变化量以待测值减健康值表示，不能换算为实际功耗。仅当两个窗口都支持线圈短路、同相分量增量大于 0.4，且早期 24 周期的端口拟合仍接近健康，才允许排除与之冲突的末段单次容量下降指示。两个窗口均显示容量下降时保留冲突。

## 用 Chrome 复核 403 µs 组

在仓库根目录按项目的浏览器测试配置安装 Playwright Core，启动同一份代码的本地 Buck 网页。验证脚本会在 Chrome 中逐份上传 CSV，核对服务器接收的文件摘要、提交的两份数据集 ID，并保存实际诊断响应与页面文字。

```sh
npm install --prefix .tmp/browser playwright-core@1.64.1
cd examples/case_c_fault_lab
node browser_batch.cjs --url http://127.0.0.1:8000 --out browser
python verify_blind.py report --browser-dir browser --require-browser
```

默认读取前述批处理生成的 `blind/` 与 `reference/healthy_C.csv`，使用本机 Chrome，可用 `CHROME_PATH` 指定浏览器程序。切换服务端口时改 `--url`，保存新一批记录时改 `--out`。输出记录中的标定摘要来自运行脚本的检出目录，请启动同一检出目录的网页服务。若只想复核随包的两份 MOSFET 样本，先解压，再运行 `node browser_batch.cjs --input samples --reference samples/healthy_C.csv --out browser_smoke`。全组报告的严格核验要求 17 份网页记录。

原 PANN 的可选对照使用 `python check_existing.py <仓库根目录> <盲测CSV> <输出JSON>`，依赖项目的 PyTorch 环境。将各记录保存为 `legacy/Run_*.json` 后重新生成报告即可并列比较。

这个验证覆盖工况 C 的单故障、无额外噪声仿真。开短路按有限阻抗实现。F12「MOSFET 驱动信号丢失」与 F13「MOSFET Vgs 过低」在本模型中产生相同的四列数据。F13 描述一种可能的现象，CSV 中的数字门极列无法给出实际栅源电压。网页会保留两个候选。
