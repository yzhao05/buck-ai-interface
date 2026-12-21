"""Searchable UI manual, reviewed against the shipped frontend.

Each entry owns explicit control IDs. Coverage tests detect newly added controls
so a frontend change cannot silently leave the assistant's manual incomplete.
No browser values, credentials or runtime DOM are copied into the knowledge base.
"""

from .faults import MAINTENANCE

UI_DOCUMENTS = []


def entry(key, title, controls, tags, content, source='frontend/app.js'):
    controls = controls.split()
    UI_DOCUMENTS.append({
        'id': 'ui-' + key, 'title': '界面说明：' + title, 'url': None,
        'tags': '界面 操作 功能 按钮 面板 ui help ' + tags + ' ' + ' '.join(controls),
        'summary': content.split('。', 1)[0][:240],
        'content': f'位置/控件：{title}。\n{content}\n这是本项目界面说明，不代表当前页面状态。实现依据：frontend/index.html；{source}。',
        'controls': controls, 'implementation_sources': ['frontend/index.html', source],
    })


entry('overview', '工作台总览与区域导航', 'workspace sidebar-panel conversation-panel analysis-panel',
      '全部 每个 所有 入门 教程 布局 总览 workspace overview panels',
      '左栏“实验与历史”包含导入波形、信号与单位映射、参数辨识设置和历史会话；中间是 AI 实验助手、任务进度和提问区；右栏是波形与辨识结果，进入参数辨识后可查看。顶部连接设置管理后端、PLECS 和备份。本条是区域目录，具体控件说明保存在各自条目中。')
entry('panes', '左右栏与分区收起/展开', 'toggle-left-pane toggle-right-pane toggle-experiment toggle-import toggle-history experiment-content import-content history-content',
      '收起 展开 左栏 右栏 实验配置 导入波形 历史会话 collapse expand',
      '左右箭头折叠/展开对应侧栏；实验配置、导入波形、历史会话标题旁的减号折叠该分区。只改变显示，不删除数据、不停止后台任务。再次点击可展开。实验配置和历史会话的折叠状态会在浏览器保存。')
entry('language', '顶部语言与服务状态', 'language-toggle connection-status close-notice notice',
      'EN 中文 英文 语言 连接状态 提示 language connection status',
      'EN/中文切换界面语言。新任务的流式说明和最终回答使用发送时的界面语言，恢复同一任务时沿用原语言。后端已连接表示后端健康检查成功，不等于模型回答或 PLECS 仿真已经成功。尚未连接时去连接设置核对地址。提示条 × 只关闭当前提示，不修复错误也不撤销操作。')
entry('csv-upload', '导入波形：拖入或选择 PLECS CSV', 'csv-file dropzone',
      '上传 导入 CSV 波形 upload import waveform',
      '点击上传区多选文件或拖入多份 CSV，逐份处理，每个文件最大 32 MiB，不设行数上限。每份 CSV 的单次导入和波形检查共用 2 分钟。批量结束时显示完成数和未通过的文件名。托管页面上传成功时服务器已保存原件和设备归属。若显示已接收但波形检查失败，可在当前数据上更正列映射后重新检查。使用本地后端时，也可在连接设置保存包含实验 CSV 的文件夹，再告诉助手文件名。助手可递归搜索该目录，找到明确匹配后直接加载，同名文件可用相对路径区分。导入后读取列、建议映射并检查数据，不会仅因上传就开始参数辨识。需要时间、电感电流、输出电压，实际 PWM 列可选。接着核对信号与单位映射。')
entry('csv-library', '内置实验示例与设备上传的历史 CSV', 'load-demo empty-demo toggle-csv-library csv-library-list csv-library-menu',
      '示例 历史CSV 下拉 文件列表 demo historical CSV library',
      '加载内置实验示例（空波形区的加载实验示例也是同一入口）加载项目示例数据，不生成一次新的实测实验。旁边下拉箭头展开/收起当前设备历次上传的 CSV 列表，包含还没有做参数辨识的文件。当前设备跨会话按文件内容去重，同名但内容不同的文件分别列出，可看 SHA-256 前缀区分。点击聊天区不会自动收起，列表内按 Esc 可收起。新会话沿用当前设备，可直接告诉助手文件名或从列表选择，文件会加载到当前会话。托管工作台直接读取服务器归档。纯本机开发模式优先校验浏览器副本。两端清单均已核对却找不到文件时，列表标记“仅有上传记录，尚未找到文件副本”。清单查询失败时提示查询不完整，可恢复连接后重试同步。确认所有副本均缺失时需重新上传原文件。', 'frontend/csv-library.js')
entry('csv-clear', '清除当前数据 ×', 'clear-data file-info',
      '清除 数据 删除CSV clear current data',
      '文件名旁的 × 清除当前后端数据集并重置实验显示。会话使用过具名设备工作区时，已归档的各设备 CSV 仍可从历史列表重新加载。始终只用默认工作区的会话同时清除本会话的 CSV 附件。已有辨识摘要仍保留。任务运行期间请等待任务结束。')
entry('mapping', '信号与单位映射及应用并检查数据', 'mapping-details map-time map-current map-voltage map-pwm time-unit current-unit voltage-unit apply-mapping',
      '列映射 时间列 电流列 电压列 PWM列 单位 mapping time current voltage units apply',
      '时间、电感电流、输出电压下拉框指定 CSV 的对应列；PWM 可不选，选中时必须是实际 0/1 开关状态而不是占空比。时间单位 s/ms/us/ns，电流 A/mA，电压 V/mV，应匹配文件原始数值。修改映射后需点击“应用并检查数据”，才重新校验、换算和显示统计；未应用时映射不可用于辨识。此按钮不启动辨识。')
entry('device-workspace', '导入波形下方的设备工作区',
      'device-workspace-input device-workspace-toggle device-workspace-list device-workspace-restore',
      '哪台设备 工作区 新建设备 切换设备 设备名 workspace device selector',
      '在「导入波形」下方输入设备名称并按 Enter 即可选用这个工作区，也可点击旁边的箭头选择已有设备。'
      '点击工作区右侧的 × 并确认可从列表删除工作区，历史 CSV、辨识结果和基准保留。重新输入原名并按 Enter 可恢复，默认工作区请留空。仅剩默认工作区时无法删除。'
      '输入设备名称后直接打开列表也会选用该名称。托管页面从同一私有归档恢复已同步的设备；刷新时先恢复当前会话，其余设备随后补入下拉列表。切换设备后，可点「加载上次波形」恢复该设备最近的 CSV。之后上传的 CSV 和完成的辨识归入所选设备。没有设备标记的旧记录归入默认工作区。', 'frontend/device-workspaces.js')
entry('device-comparison', '波形与辨识结果对比：选择参考与待测记录',
      'comparison-mode compare-maintenance compare-fault baseline-save baseline-reload compare-method compare-wave-a compare-wave-b compare-run-a compare-run-b compare-reference-source compare-healthy-reference compare-use-agent compare-diagnose compare-conclusion compare-explain compare-export compare-pdf compare-json',
      '两次结果对比 设备 波形叠加 参数趋势 健康 感性容性衰退 器件短路 开路 人工判定 解释 导出 comparison waveform overlay results',
      '点击右栏标题旁的下箭头，选择「波形与辨识结果对比」。选择「参数退化监测」查看基准与退化，或选「突发故障诊断」检查波形与器件故障。切换入口会清空人工判定和健康确认。在当前设备的记录里选参考 A 和待测 B，查看测量波形叠加、两次辨识的参数值与状态。'
      '两种分析共用上方的「设备基准参数」。切换时保留基准框和未保存的输入，可保存当前设备已确认的 L、rL、Cw、C、rC、ESL 和 Ron。七项填齐后点击「保存基准参数」，切回同一设备可查看或更新。'
      '波形选择框下分别列出 A、B 可绘制的信号及数量。电感电流、输出电压和实际门极 PWM 按信号类型对齐。只有一侧含某个信号时，这张图只画该侧并标明「仅 A」或「仅 B」。'
      '参数退化监测显示参数趋势折线图，突发故障诊断按设备基准、A、B 展示各参数。结果标题右侧可选择辨识方法。PANN 七参数选择使用全部留空、实际门极 PWM 的完整功率级结果，按 CSV 内容和信号映射关联两侧波形。'
      '确认波形 A 为相同初态和工况的健康参考后，可用两份记录的实际门极、电流和电压检测变化，并查看候选原因。可手动启用 DeepSeek 参与判断，保留 Python 初判。'
      '在「对比结论」将参考波形来源设为 auto：已保存七参数时，用待测 B 从上电开始的实际 PWM 生成七参数模型参考，显示预测与实测绕组电流、端电压及时间加权 RMSE。Vin、固定负载和频率取匹配 B 的选中辨识记录，缺失时取左侧设置，模型采用标准反馈电路和 12 V 电容初态。单份 B 即可使用。要按实测健康 A 定位故障，切到「突发故障诊断」，再确认 A 的健康工况。'
      '人工判定、波形检测和参数变化分别展示。让 Agent 解释或导出对比报告时会使用界面上所选的 A、B 记录。'
      '分阶段维护的场景名称为' + '，'.join(
          f'{key} {name}（{change}）' if change else f'{key} {name}'
          for key, (name, _, change) in MAINTENANCE.items()
      ) + '。旧版 Buck_C_19 的 M 编号不同，请按归档与文件名核对。T01 负载突增属于正常工况变化。'
      'C01 电容量突降、C02 电容 ESR 突增是运行中突变的标定案例，与维护趋势分开。', 'frontend/comparison-view.js')
entry('parameter-trends', '参数退化监测：选择参数和 CSV 查看辨识趋势折线图',
      'trend-parameters trend-files trend-all trend-none trend-combined trend-split trend-group trend-local-open trend-local-file trend-local-clear',
      '维护 参数变化 电感 电容 曲线 勾选 CSV 多个文件 趋势图 maintenance parameter trends line charts CSV selection',
      '在设备基准下方选择「参数退化监测」。在「参数辨识结果对比」中，展开「显示参数」勾选最多两个参数，默认显示 L 和 C。换图前先取消一项。'
      '「纳入的 CSV」默认勾选当前设备和辨识方法的全部结果，可逐条勾选或全部选中、全部取消。同一 CSV 多次辨识可按时间和记录号区分。'
      '分图按辨识时间从早到晚编号，虚线表示已保存的设备基准。Δ 表示首末两条估计值的相对变化。'
      '点「L / C 同图」以首条同时具有有效 L、C 估计的记录为 100%，同图比较保留率，悬停、轻触或用方向键查看 µH 和 µF。可按 M 组及 T 阶段查看已选记录和健康基准。'
      '「打开趋势 CSV」按行预览本地 stage,L_uH,C_uF 三列趋势表，不写入设备档案或参与阈值检查。'
      '未辨识的 CSV 没有参数结果，忽略或不可辨识的值不连线。趋势图筛选不改变 A/B 波形、解释或导出报告。', 'frontend/comparison-trends.js')
entry('workspace-commands', '用 DeepSeek 对话操作工作台与发起对比', '',
      '聊天指令 发起对比 最近两次 选择波形 筛选方法 基准 对比报告 自然语言 workspace commands compare by chat',
      '说“对比当前设备最近两次七参数 PANN 结果”可直接打开右栏并选择方法及记录。说“以 healthy.csv 作 A、test.csv 作 B，解释波形差异”可按当前设备的文件匹配；同名多条时可指定记录 ID。'
      '说“导出当前对比报告”使用当次选择。指定方法可用 pann、circuit_fit、weighted_integral；历史积分记录可用 integral。PANN 需要已完成的七参数实测门极记录。只问“怎么用”时提供说明。'
      '也可要求切换设备、展开面板、调整波形显示、选结果或打开设置。例如“把当前波形放大到 20 至 22 微秒”使用 zoom，start_s=0.000020、end_s=0.000022，单位为秒。“恢复全时段”使用 view-full。配置和开始辨识沿用专用辨识工具。文件选择、凭据和健康工况确认由用户在定位到的原控件完成。控件禁用、记录不足、同名多条都会影响可执行性。', 'frontend/workspace-commands.js')
entry('baseline-manuals', '知识库手册与阈值 · L / C',
      'baseline-manual-panel manual-L-source manual-L-part manual-L-basis manual-L-drop manual-L-rise '
      'manual-C-source manual-C-part manual-C-basis manual-C-drop manual-C-rise manual-C-esr',
      '设备基准 维护 电感 电容 手册 退化阈值 增长阈值 ESR component manual thresholds',
      '在设备基准下展开知识库手册与阈值，分别选择 L、C 手册，可选料号。只有点击填入标称值才会替换已输入的设备值。'
      'FR-A 容量耐久限值依赖额定电压与初始实测容量。工程预警值须按工况确认，ESR 增长与损耗角正切不同。'
      '保存基准后，参数退化监测对勾选的辨识记录检查阈值。支路突变前拟合的参数不用于评估突变后退化。', 'frontend/baseline-manuals.js')

entry('baseline-values', '保存当前设备的七项已确认基准', 'baseline-L_uH baseline-rL_ohm baseline-Cw_pF baseline-C_uF baseline-rC_ohm baseline-ESL_nH baseline-Ron_ohm',
      '保存基准 七个值 用户确认 单位 L C rL Cw rC ESL Ron baseline save seven reference',
      '说“保存当前设备基准，L=68 µH、rL=0.22 Ω、Cw=47 pF、C=330 µF、rC=0.12 Ω、ESL=22 nH、Ron=0.065 Ω”。依次设置所给控件，再调用 baseline-save。'
      '完整七项才可首次保存，主电感和输出电容必须大于零，寄生项允许为零。刷新和切换设备后按设备读取；并发冲突时点击 baseline-reload。参数图每行的 baseline 是独立保存的设备值，A、B 取自实际辨识记录。', 'frontend/device-baseline.js')
entry('fault-library', '突发故障诊断中的故障知识库与元件筛选',
      'fault-library fault-library-component fault-library-search fault-library-reset fault-library-count fault-library-results fault-library-retry',
      '按元件分类 选择元件 搜索 编号 名称 旧称 别名 查找 故障机理 元件类型 fault library component filter search',
      '右栏「波形与辨识结果对比」→「突发故障诊断」→「故障知识库」。连接后端后可直接查阅，无需上传 CSV 或调用模型。'
      '在「全部元件」选择电容、电感、MOSFET、续流二极管、驱动电路或负载，再按编号、中英文名称、旧称或关键词搜索。'
      '展开条目可看支持线索、反向证据和核验方法。「重置筛选」恢复完整目录。'
      'F01–F13 是 13 个故障候选。C01、C02 为电容参数突变对照。T01 负载突增属于工况变化。'
      'F12 归入驱动电路，F13 归入 MOSFET。元件分类不改变诊断结论。', 'frontend/fault-library.js')
entry('fault-diagnosis', '对比视图底部的器件故障检测与健康参考对照',
      'fault-panel fault-choose fault-file fault-map fault-time fault-current fault-voltage fault-pwm fault-time_unit fault-current_unit fault-voltage_unit fault-use-agent fault-run',
      'MOSFET 开路 短路 电感 电容 二极管 负载突变 故障定位 原因 异常起点 健康波形 fault detection short open healthy reference measured gate',
      '「器件故障检测」仅在右栏「波形与辨识结果对比」的「突发故障诊断」底部显示，需先导入待测 CSV。用户要求打开此栏时，切换到对比视图并展开 fault-panel；用户另外选择的健康参考 CSV 与当前导入的待测 CSV 配对。两份记录应具有相同工况、初态，均从启动开始，前五个开关周期应健康。'
      '分别核对时间、绕组电流、输出端电压、实际门极 PWM 四列及单位，点击「对比波形并检测故障」，即可查看异常起点和候选解释。'
      '查看物理特征，比较异常前后与末段的时间均值、峰峰值、分位纹波、门极平台斜率和恢复情况。对照候选知识卡的支持线索、反向证据和核验方法。'
      '若采样和窗口足够，候选卡还会列出端口拟合比值、归一化电压跳变或高低电平斜率差比。端口拟合不等同于器件实测。'
      '区分电容开路和接触不良时，检查参考负载、开路条件覆盖比例和局部回落次数。区分线圈短路与降感时，比较前后两个窗口的斜率衰减和基波同相分量变化。'
      '在任一入口手动启用 DeepSeek 后再检测，模型可查看候选、波形特征、匹配的 PANN 参数变化，检索故障知识、手册和历史案例，追加计算并给出判断或保留不确定性。无法完成时保留 Python 初判。'
      '另可在 A/B 对比后点「让 Agent 解释对比结果」，把对比摘要提交给已连接的模型。需要 PANN 证据时，两侧辨识记录的文件和列映射应分别与原波形一致。'
      '可单独使用此功能。PANN 拟合误差和「需复核」评价只反映参数拟合。故障候选来自工况 C 的 PLECS 标定，依赖健康参考特征和异常后数据长度。'
      '正常负载改变也会引起波形变化。F12 MOSFET 驱动信号丢失与 F13 MOSFET Vgs 过低在现有记录中无法区分，会同时列出。'
      'F13 描述预期开通时的候选现象。门极 PWM 只有高低电平，无法读出实际栅源电压。', 'frontend/fault-diagnosis.js')
entry('identification-panel', '进入参数辨识 / 退出辨识', 'enter-identification leave-identification identification-content identification-form',
      '进入 退出 参数辨识 基本信息 enter leave identification',
      '进入参数辨识打开左侧参数表单和右侧分析区域；退出辨识收起辨识界面。这些按钮切换界面，不等于开始计算或取消已提交的任务。真正计算使用“开始参数辨识”。')
entry('pwm-source', 'PWM 来源', 'pwm-source controller-settings',
      'PWM来源 自动 实测 重建 pwm source measured controller auto',
      '七参数 CircuitFit 在自动模式下优先回放已映射的实测门极，缺少门极列时使用模型闭环。用户也可显式选择门极回放或模型闭环。完整非理想 PANN 从上电时刻回放已映射的实测门极，缺少 PWM 列时无法启动。门极回放和闭环仿真均计入取样电流，使用电路编辑器保存的反馈参数。简化模型的自动选项在映射中有 PWM 列时使用实测状态，否则使用已知控制器重建；CSV 实际开关状态：必须有实际 0/1 PWM 列；三列 CSV·已知控制器重建：使用训练电压和已确认 RC 控制电路生成 PWM。重建仅适用于固定接线的非同步 Buck，固定已知 R 识别 L/C，CSV 从 t=0 开始、负载恒定、结束小于1 ms。重建不是测量；留出段用预测电压自主闭环。')
entry('controller-confirm', '确认电路配置', 'controller-confirmed',
      '确认 接线 参数 controller confirmed topology',
      '只有实际电路接线与默认图一致、参数与当前设置一致，才选已确认。简化模型依赖训练电压重建 PWM 时需要确认。七参数自主闭环使用模型上电状态。修改电路设置、输入电压、频率、负载后通常需重新确认。上传参考图不能自动确认，也不能改变计算模型的固定拓扑。')
entry('pwm-denoise', '重建电压去噪与去噪窗口', 'pwm-denoise pwm-filter-cycles',
      '去噪 SG 平滑 Modified-sinc FIR 滤波 窗口 pwm_denoise pwm_filter_cycles denoise filter',
      'SG 平滑是基线，Modified-sinc FIR 是候选，不去噪用于对照。去噪窗口以开关周期计，界面范围0.1～8，默认6。只处理训练段用于 PWM 重建的电压，原始电流/电压仍用于辨识；不修改真实控制器，不增加锁存。仅控制器重建模式生效，不保证窗口更大更准确。')
entry('pwm-quality', 'PWM 重建质量检查', 'pwm-quality-details pwm-quality-summary pwm-quality-json',
      'PWM质量 拒绝 停止 质量检查 quality reconstruction',
      '展开查看重建 PWM 的质量结论与详细数据。质量检查不通过会停止该次计算，应依据具体原因检查频率、去噪、接线和时钟等，不能把失败状态解释为成功辨识。')
entry('vin', '输入电压 Vin', 'vin circuit-vin', '输入电压 vin input voltage',
      '输入电源电压，单位 V，界面0.1～2000、默认28。用于 Buck 物理模型，应填实际已知输入，不是输出电压或待辨识量。电路编辑器中的同名值保存后同步到左栏；重建模式改动后需重新确认接线参数。')
entry('frequency', '开关频率', 'frequency circuit-frequency', '开关频率 frequency_hz switching frequency kHz',
      '界面单位 kHz，0.1～2000、默认100；后端使用 Hz。用于开关周期、PWM重建、按周期定义的训练/去噪窗口；“末10周期”视图也使用频率。不是 CSV 采样率。电路编辑器保存后同步到左栏。')
entry('fit-mode', '辨识目标 LC / LCR / LC_RL_RC / FULL_STAGE 与已知负载', 'fit-mode fixed-r circuit-fixed-r fixed-r-label',
      '辨识目标 LC LCR 固定负载 已知负载电阻 resistance_ohm mode load resistance',
      'FULL_STAGE 按模型上电初态与固定内部步长拟合七项器件，支持模型闭环或实测 PWM 回放。LCR 联合估计电感L、电容C、负载R；LC只估计L/C，R使用填写的已知负载，单位Ω、默认6，必须大于0.01且不超过100000。R不是ESR或电感绕组电阻。LC_RL_RC固定负载R、联合估计L/C及未指定的电阻；每项rL/rC正数固定，留空估计、0忽略该项。控制器重建支持LC和LC_RL_RC。电路编辑器的已知负载保存后同步左栏。')
entry('method', '计算方法：开关电路波形拟合 / PANN / 抗噪加权积分',
      'fit-method method-hint pann-settings circuit-fit-seeds seed-stage-l seed-inductor-resistance seed-stage-cw seed-stage-c seed-capacitor-esr seed-stage-esl seed-stage-ron',
      '计算方法 PANN 加权积分 weighted_integral method PyTorch 灰色 CircuitFit 优化初值 starting values multistart',
      'FULL_STAGE 选用 CircuitFit 并回放实测 PWM 时，若 L 和 C 都待估，可在初值设置中为未知器件填写拟合起点，留空使用自动起点。已知值和忽略项在电路参数栏设置。程序比较多个起点的训练误差，显示选中解和自定义起点的结果。选择 PANN 时映射实测门极、L/C 留空，负载固定，五项寄生分别留空估计或填写固定值，按模型上电初态连续预测。完整非理想 PANN 仅辨识 L/C 时使用积分初值和 Adam，同时辨识寄生项时以训练段电压、电荷平衡初始化并用阻尼 Gauss–Newton 联合训练。简化模型的抗噪加权积分直接输出积分估计，无需 PyTorch。简化 PANN 以积分估计为初值继续优化参数与状态，需要后端PyTorch可用；不可用时选项禁用。PANN不保证更准确。切换方法会显示/隐藏PANN专属设置。')
entry('pann-state', 'PANN 窗口初值', 'pann-state', '窗口初值 联合估计 固定测量初值 pann_initial_state initial state',
      '联合估计从含噪训练数据优化窗口初始电流/电压，另有50轮状态预热；固定测量初值把每个训练窗口起点的测量值作为初始条件，是对照选项。仅适用于简化 PANN。留出验证连续运行，不逐窗口重置状态，也不以干净参考选初值。')
entry('pann-window', 'PANN 窗口长度', 'pann-cycles', '窗口长度 自动 训练噪声 pann_window_cycles window length',
      '自动按训练噪声选择，或明确1/2/3个开关周期。用于简化 PANN 训练窗口，不是总辨识区间，也不是去噪窗口。更长不一定更准确；加权积分方法不使用该PANN设置。')
entry('pann-epochs', 'PANN 训练轮数', 'pann-epochs', '轮数 训练 epochs training iterations',
      '界面10～300，默认200，控制PANN训练轮数；简化模型联合优化窗口初值时另有50轮预热；完整非理想模型从上电状态连续训练。L、C 和寄生项联合估计时，所填轮数为上限，下一步更新达到数值精度时提前结束，结果中记录实际轮数和停止原因。增加轮数不保证参数更准；积分方法不使用此值。')
entry('interval', '开始时间 / 结束时间', 'start-ms end-ms', '区间 起点 终点 时间 start_s end_s interval ms',
      '界面单位ms，后端为秒；留空使用可用数据的对应端点。选择恒定负载且有效的辨识区间，必须开始早于结束。重建模式要求从0开始并结束于1ms前，示例建议0～0.8ms。图上拖动缩放不是修改此处辨识区间。')
entry('train-fraction', '训练区间占比', 'train-fraction train-label', '训练 留出 验证 比例 train_fraction split heldout',
      '滑块50%～85%、步长5%、默认70%。在选定区间按时间取前段训练、后段留出验证，不是随机分样本。同记录留出不等于独立工况验证。提高训练占比会缩短留出段，不保证结果更准。')
entry('identify', '开始参数辨识与任务状态', 'identify job-status fit-elapsed identify-complete-hint',
      '开始 计算 禁用 灰色 等待 已完成 identify start disabled',
      '提交当前CSV、已应用映射和设置进行真实数值辨识并显示任务状态。需后端连接、有效数据/配置、可用方法、控制器必要确认，且不能与进行中的任务冲突；同配置已完成时提示修改参数再运行。按钮灰色有多种原因，需结合当前状态判断，不能仅凭说明猜原因。训练状态下方按秒显示后端 PANN 训练阶段用时，恢复运行中任务时接续计时。完成后显示总用时和已记录的训练用时，并保存本会话实验摘要。')
entry('circuit', '参考电路预览与放大 / 编辑', 'edit-circuit circuit-preview circuit-dialog circuit-fields circuit-drawing close-circuit',
      '参考电路 放大 编辑 拓扑 circuit editor preview',
      '开启寄生电阻时，缩略图显示 PLECS 非理想 Buck 参考工况。点击放大/编辑可查看原图。七参数模式在参数栏填写七个器件值，简化模式可点击下方接线图参数聚焦输入框。上传图优先显示。默认非理想参考图中的七项器件仅标名称和符号，辨识设置来自表单。关闭 × 丢弃未保存草稿。', 'frontend/circuit.js')
entry('circuit-image', '上传电路图片 / 交给助手分析 / 恢复默认图', 'upload-circuit circuit-upload-edit circuit-file attach-circuit-image show-default-circuit circuit-default-edit',
      '电路图片 上传 识图 恢复默认图 attach circuit image default',
      '上传PNG/JPG/WebP、最大5MB，压缩后作为参考图随会话保存同步，不自动提取并写入参数。“交给助手分析”将电路图片附加到当前提问，仍需发送消息。“恢复默认图”清除当前参考图片、显示固定接线示意，不重置参数；编辑窗口内操作先改草稿。识图建议须核对。', 'frontend/circuit.js')
entry('circuit-save', '恢复默认参数 / 保存电路设置', 'reset-controller save-circuit circuit-form',
      '恢复默认参数 保存电路设置 reset save controller',
      '恢复默认参数将编辑器各数值（含Vin、频率、已知负载）恢复默认草稿，不等于恢复默认图。保存电路设置校验数值和占空比上下限，将控制器及公共参数写回当前会话，关闭窗口；随后需重新确认电路，结果需要重新辨识。', 'frontend/circuit.js')
entry('controller-resistors', '控制器 R1 / R2 / R3 / R4', 'circuit-R1_ohm circuit-R2_ohm circuit-R3_ohm circuit-R4_ohm',
      'R1 R2 R3 R4 反馈 补偿 电阻 controller resistors',
      '编辑器单位kΩ，默认R1=11、R2=85、R3=120、R4=47。固定接线：vo经R1到va；va与vm间R2和C2并联；vm经R4接地；vm经C3到vb再经R3到运放输出。它们是反馈/补偿元件，不是功率负载R。分别改变反馈网络动态，其关系由控制电路KCL决定，不是任意PID系数。', 'frontend/circuit.js')
entry('controller-capacitors', '控制器 C2 / C3 与初始电压', 'circuit-C2_F circuit-C3_F circuit-initial_c2_V circuit-initial_c3_V',
      'C2 C3 初始电压 initial_c2_V initial_c3_V controller capacitors',
      'C2/C3为补偿电容，单位nF，默认1.1/2.7，不是待辨识输出电容C1。C2初始电压=va−vm，C3初始电压=vb−vm，单位V，默认均0；表示t=0控制器电容状态，不是PANN窗口电压初值。影响控制器启动与PWM重建。', 'frontend/circuit.js')
entry('controller-gain', '运放增益与参考电压', 'circuit-opamp_gain circuit-reference_V',
      '运放增益 参考电压 opamp_gain reference_V gain reference',
      '运放增益无单位，默认1e6，保留有限增益模型；参考电压单位V，默认5，是控制器参考端值，不等于功率输出电压目标的直接数值。输出关系还由反馈网络决定。', 'frontend/circuit.js')
entry('controller-pwm', '调制增益、占空比上下限、载波初始相位', 'circuit-pwm_gain circuit-duty_min circuit-duty_max circuit-carrier_phase_at_t0',
      '调制增益 占空比 限幅 载波 初始相位 pwm_gain duty_min duty_max carrier_phase_at_t0',
      '调制增益默认0.25，将运放控制输出缩放为调制量；占空比下限默认0.1、上限0.9，均为0～1比例且下限必须小于上限。载波初始相位以周期计，范围0≤相位<1、默认0，不是角度或秒。共同决定重建PWM的幅度约束和时钟对齐，应按实际仿真填写。', 'frontend/circuit.js')
entry('history', '历史会话列表 / 新建会话', 'history-list new-chat',
      '历史会话 新建 清空 重置 new chat history conversation',
      '点击历史项切换并恢复其消息、表单、实验和可恢复附件；点击新建会话会保存现有历史并打开新会话，不是删除历史。新会话不自动继承当前CSV。正在运行或保存失败时可能阻止切换。', 'frontend/history.js')
entry('delete-chat', '删除当前会话', 'delete-chat', '删除 会话 不可撤销 delete conversation',
      '经确认后删除当前会话、实验记录及浏览器/后端保存的CSV；离线删除将在重连后同步，不能撤销。与新建会话、清除当前数据不同。纯询问该按钮用途不授权执行删除。', 'frontend/history.js')
entry('sync', '立即同步与备份状态', 'sync-now sync-verify sync-status history-status csv-storage-status',
      '同步 备份 恢复 存储 sync backup archive',
      '魔搭工作台在服务器归档会话、实验记录和CSV，浏览器在内存中暂存新内容，网络中断时请保持页面打开。旧浏览器副本经持久存储核对后清理。纯本机开发模式仍使用双端备份。立即同步按版本合并档案，优先处理当前会话，其余分批后台继续；未变化的会话跳过全文传输。状态显示会话处理及CSV上传、下载进度，后台处理不会替换正在编辑的界面。CSV上传与下载仍校验SHA256，平时复用已校验文件版本；距上次校验超过一天时再次核验，校验备份完整性可手动逐个核验全部CSV，耗时较长。以同步状态判断是否完成；仅本地存在不代表已备份。后端存储若非持久卷，跨部署仍可能丢失。同步不是开始辨识，也不是下载报告。', 'frontend/sync.js')
entry('experiment-history', '已保存实验', 'experiment-history experiment-runs',
      '已保存实验 次数 摘要 experiment history saved runs',
      '每次完成辨识后保存实验摘要，切换方法或PWM不覆盖旧记录。记录展示文件、方法、PWM和参数，可让助手比较同会话多次实验。摘要不等于完整原始CSV、全波形或逐轮训练数据；不能把同一文件多次计算当作独立实验。', 'frontend/experiments.js')
entry('conversation-search', '会话检索 / 填写检索问题 / 查看消息来源', 'analysis-history compare-analyses',
      '会话检索 填写检索问题 展开检索来源 收起检索来源 查看消息 全文 片段 search conversation sources',
      '会话检索面板显示可检索消息，填写检索问题只在空输入框放入带省略号模板，不自动发送；替换主题后发送。Agent可检索本会话记录、分片读取长文并引用原文。回答旁来源箭头展开/收起来源，查看消息定位原消息，片段不代表全文已读。此功能与数值实验记录不同。', 'frontend/analyses.js')
MAINTENANCE_GUIDE = {
    'zh': (
        '1. 在左侧“导入波形”的“设备工作区”输入设备名并按 Enter，或用箭头选择已有设备。托管页面刷新后从同一私有归档恢复已同步的工作区。'
        '把待测 CSV 拖入“拖入 PLECS CSV”或点击选文件，原文件最大 32 MiB。'
        '如已上传，点“加载内置实验示例”旁的“选择历史 CSV”箭头，选择当前设备的文件；未做过辨识也可以选。已有待测数据时直接核对“信号与单位映射”；'
        '检查时间、电感电流、输出电压和单位。故障检测还需把实际门极列映射为 PWM；修改后点“应用并检查数据”。'
        '2. 手册可选，每份 PDF 最大 8 MiB。聊天框下方“添加附件”→“添加 PDF”，选厂家 PDF，输入具体问题并发送，例如请按料号列出额定值、测试条件和页码。'
        '普通 PDF 问答最多支持 40 页、提取文本 24000 字符。长手册可只导出相关页，扫描页或曲线可附截图。若要整理手册供项目复用，在同一菜单选“用 OpenAI 整理手册并存入共享知识库”；'
        '选择 PDF 即启动共享导入，需后端已连接 OpenAI。在聊天框上方查看手册导入进度和保存结果；× 可收起该记录。'
        '需要拟合前检查时，切换右栏到“波形与辨识结果”，在“波形观测”旁点“分析波形”。可疑波形会打开对比页供排查，检查本身不会启动训练。'
        '3. 在右侧对比页按入口操作。两种分析共用设备基准参数。「参数退化监测」默认显示 L 和 C 折线图，可在“显示参数”勾选最多两个参数，在“纳入的 CSV”选择辨识记录。解释和报告仍使用 A/B。「突发故障诊断」用当前待测 CSV 直接检测时，在该页底部展开“器件故障检测”，点“选择健康参考 CSV”。'
        '两份记录须同电路、同初态、同工况，从启动开始，有实际门极 PWM 和故障前健康波形。核对健康参考的四列及单位，点“对比波形并检测故障”查看异常时刻和候选原因。'
        '4. 需要对比解释或报告时，在上方选本设备的“参考波形 A”和“待测波形 B”，或选同一辨识方法的两条结果。'
        '要把 A/B 的故障检测结论用于对比，选两份含实际 PWM 的原始 CSV，核实并勾选 A 健康且初态、工况相同后，点“检测波形差异原因”。'
        '“让 Agent 解释对比结果”和“导出对比报告”使用上方选中的对比记录，底部独立检测的参考文件与结论不会自动带入。'
        '需要中止时，展开“Agent 任务进度与恢复”。“终止 Agent 任务”只停止助手；“停止当前任务”同时停止本会话的训练、后续计划和手册导入。界面先解锁，以随后显示的后台确认状态为准。'
    ),
    'en': (
        '1. In Import waveforms, enter a name in Device workspace and press Enter, or use the arrow to choose an existing device. On reload, the hosted app restores synced workspaces from the same private archive. '
        'Drop the subject CSV on Drop a PLECS CSV, or click to browse. The original CSV can be up to 32 MiB. '
        'For a previous upload, click the Choose a previous CSV arrow beside Load built-in example. Pick a file for the current device, including one you have never used for identification. If the subject is loaded, go to Signals & units. '
        'Check time, inductor current, output voltage and units. For fault detection map the measured gate column to PWM; after edits click Apply & check data. '
        '2. A manual is optional. Each PDF can be up to 8 MiB. Below the chat input, select Add attachment → Add PDF, choose the manufacturer PDF, then send a question asking for the part number, ratings, test conditions and page numbers. '
        'Chat PDF attachments support up to 40 pages and 24,000 extracted characters. Export the relevant pages from a longer manual, or attach screenshots of scanned pages and plots. For project-wide reuse choose Import manual into shared knowledge base with OpenAI in the same menu. '
        'Selecting the PDF starts the shared import and requires an OpenAI connection on the backend. Follow Manual import progress above the input. The × hides that record. '
        'For a pre-fit check, switch the right panel to Waveforms & results and click Analyze waveform beside the waveform heading. A suspected issue opens the comparison view for investigation. The check does not start training. '
        '3. Both views share the device baseline. Degradation Monitoring plots L and C by default. Use Parameters to choose up to two charts and CSV selection to include runs. Reports and explanations still use A/B. In Fault Diagnosis, to check the currently imported subject, open Component fault detection at the bottom of that view and click Choose healthy reference CSV. '
        'Both runs must match in circuit, initial state and operating conditions, start at power-up and contain measured gate PWM and healthy pre-event samples. '
        'Check the four reference columns and units, then click Compare waveforms and detect faults to see the estimated onset and candidate causes. '
        '4. For an explanation or report, select Reference waveform A and Test waveform B above, or two identification results for the same method. '
        'To include the A/B fault check, select two original CSVs with mapped gate PWM, confirm that A is healthy with matching conditions and click Check for fault signatures. '
        'Ask the agent to explain and Export comparison report use the selected comparison records. The separate check at the bottom does not populate that comparison. '
        'To stop work, expand Agent task progress and recovery. Stop Agent task ends the assistant task. Stop current tasks also stops training, pending plan steps and manual imports for this conversation. Controls unlock immediately; check the subsequent backend acknowledgement.'
    ),
}

entry('maintenance-guide', '参数退化监测与突发故障诊断：CSV、手册与操作步骤', 'open-maintenance open-fault-diagnosis',
      '维护指南 维护分析 故障诊断 上传CSV 分析厂家手册 步骤 maintenance walkthrough manual fault analysis', MAINTENANCE_GUIDE['zh'], 'frontend/comparison-view.js')
entry('chat', 'AI 实验助手：输入、发送与快捷提问', 'chat-input send-chat chat-form chat-context chat-mode',
      '提问 发送 快捷 理解我的仿真波形 分析误差 规划下一步 维护分析 参数退化监测 故障诊断 突发故障诊断 chat send prompt maintenance fault analysis',
      '发送键左侧的聊天模型菜单可选择 DeepSeek 或 GPT-6.1 Terra。从下一条消息起使用所选模型，浏览器按后端地址记住选择。输入最多4000字符；发送箭头或Enter提交，Shift+Enter换行。欢迎区前两个快捷问题直接发送给助手。“参数退化监测”和“突发故障诊断”分别打开参数退化和故障检测视图；会话忙时仍可进入，待当前任务结束后在同一设备和会话的对比页发送一份操作指南；空闲且已连接时直接发送；从突发故障诊断进入且已导入待测数据时会展开器件故障检测。上下文标签表示关联数据。工具由Agent按问题与已有证据选择，不强制检索；执行辨识、改参数、仿真须依据明确请求。')
entry('reasoning', '回答模式：快速 / 思考', 'reasoning-mode',
      '快速模式 思考模式 reasoning thinking fast low high',
      '默认使用思考模式。DeepSeek 快速模式关闭思考，思考模式开启思考。GPT-6.1 Terra 快速模式使用轻度推理（low），思考模式使用高强度推理（high）。都可使用同一工具目录，应用不限制每条回答的耗时、费用和模型调用次数，输出长度由模型服务决定。不是计算方法，也不会切换PANN/积分。模式随会话保存。费用元数据保留在会话记录中，不在回答下方展示；它是本轮本地USD估算，不是DeepSeek账户账单或每日花费，不能与平台显示的人民币金额直接比较。完整响应按服务商返回的用量估算费用；DeepSeek 默认采用对应模型高峰价格，Terra 使用 OpenAI 标准价格，缓存输入单独计价。')
entry('chat-collapse', '聊天输入框：收起 / 展开', 'toggle-chat-compose compact-chat-images',
      '输入框 回复框 收起 缩小 展开 箭头 单行 草稿 collapse expand composer compact',
      '左上角箭头把聊天输入区域收成一行，保留文字输入和发送按钮，再点可展开。只改变显示，不清空草稿、图片或回答模式，不停止Agent。收起时附件菜单、回答模式和上下文标签隐藏；有待发图片或 PDF 时，附件数量按钮仍可见，点击展开检查附件。Enter发送；Shift+Enter展开并换行。浏览器记住收起状态。')
entry('chat-images', '聊天附件：图片、电路图、PDF 和厂家手册入库', 'manual-file manual-progress manual-close manual-reconnect chat-attachment-choice chat-pdf-file chat-image-file chat-image-list chat-image-dialog close-chat-image reuse-chat-image chat-image-preview',
      '添加图片 添加电路图 粘贴 拖入 移除 附加到当前提问 image attachment preview reuse',
      '选择「用 OpenAI 整理手册并存入共享知识库」并上传 PDF 会启动后台任务。AI 识别图例、单位和两轴刻度，程序按原图取点，AI 复核采样叠图后自动保存到项目共享知识库。无法确认的曲线仅保留说明和页码。输入框上方的手册导入进度展示实际执行的步骤、曲线页码和保存结果。条目格式错误会自动重提取一次，再次失败时列出字段原因。进度查询中断后可点击「重新查看进度」。右上角的 × 可关闭当前进度框，后台继续导入。下次上传手册会显示新任务的进度。导入期间可继续聊天。旧版导入曲线重新上传原 PDF 后会自动复核。添加附件下拉框提供添加图片、添加电路图和添加 PDF。每次可选一份 PDF，重新选择会替换待发 PDF，发送后助手收到标有页码的可提取文字；扫描页可另发截图。添加附件与回答模式同一行，位于模式选择左侧；窄聊天区仍保留该顺序，服务信息另行显示。选择、粘贴或拖入PNG/JPEG/GIF/WebP，每次最多3张、单张最大8MB；压缩后发送，GIF只取首帧。添加电路图优先使用已保存参考图，没有上传图时把当前默认图及参数标注转成图片；输入框为空时填入分析提示，仍需发送。待发缩略图的移除按钮只移除本次附件；点击图片可放大，关闭只关闭预览，附加到当前提问复用预览图。历史提到图片不等于本轮重新附带原图。', 'frontend/chat-images.js')
entry('agent-progress', 'Agent 任务进度与恢复面板', 'agent-progress agent-status agent-preview',
      '任务进度 状态 流式 回答 Harness agent progress',
      '显示Agent工具执行状态和逐步到达的回答文本，不显示内部推理。任务完成、失败、中断、停止含义不同；连接断开时后台可能继续运行。折叠面板不停止任务。', 'frontend/agent-harness.js')
entry('agent-steer', '追加指令 / 发送追加指令', 'agent-instruction agent-steer',
      '追加指令 补充 方向 停止条件 steer instruction',
      '向当前活跃Harness任务补充排查方向或停止条件，最多4000字符；空内容或没有当前任务不发送。不是发起独立新聊天，也不是修改正在执行的数值算法参数。', 'frontend/agent-harness.js')
entry('stop-current', '停止当前任务 / Stop current tasks', 'stop-current-tasks',
      '停止训练 停止辨识 停止全部 当前会话 cancel training stop tasks',
      '任务进度面板的第四个按钮用于停止本会话的 Agent、排队或执行中的辨识和后续计划，并释放界面。若后台未确认，请检查连接后再次点击。已交给外部 PLECS 的仿真需在 PLECS 中确认。', 'frontend/app.js')
entry('agent-stop', '终止 Agent 任务 / 找回或恢复任务', 'agent-cancel agent-resume',
      '停止任务 终止 取消 中断 找回 恢复 agent cancel stop terminate resume recover',
      '终止当前 Agent 后可直接发送新任务。已终止的任务不能恢复，已经完成的修改和计算会保留。找回/恢复可以重新连接运行中的任务、取回已完成的回答，或尝试恢复意外中断和失败的任务。已执行实验复用证据，状态未知的操作不应盲目重做。恢复产生的配置建议不会自动应用到可能已变更的界面。结果分析任务绑定提交时的快照，与当前结果不同时会提示重新选择。', 'frontend/agent-harness.js')
entry('plan', '辨识计划面板：折叠、继续、取消与关闭', 'identification-plan identification-plan-details plan-continue plan-cancel plan-close plan-progress plan-runs',
      '计划 排队 多组 继续计划 取消后续任务 关闭卡片 identification plan continue cancel dismiss',
      '点击标题左侧箭头可折叠详情，标题上的完成进度仍会更新，计划继续运行。展开可查看文件、每组进度和暂停原因。继续计划按原配置接续未完成步骤，须满足数据、任务状态和必要确认。取消后续任务会保留已完成结果，当前正在执行的数值辨识仍会完成。计划完成或取消后，右上角 × 可关闭卡片；刷新当前标签页仍保持关闭，辨识记录可从右栏查看。', 'frontend/identification-plan.js')
entry('statistics', '右侧波形统计卡片', 'stat-voltage stat-current stat-duration stat-points',
      '平均输出电压 电感电流RMS 数据时长 数据点 时间加权 statistics RMS duration',
      '平均输出电压单位V、电感电流RMS单位A，均为当前已分析数据全段的时间加权统计；数据时长单位ms。不是参数真值、不是留出RMSE，也不随图形局部缩放变成该局部统计。')
entry('waveform', '波形观测：全段 / 末10周期 / 框选缩放', 'analyze-waveform wave-review-fault wave-review-fit view-full view-tail current-chart voltage-chart pwm-chart chart-container chart-tooltip',
      '全段 末10周期 波形 缩放 双击 测量 模型预测 waveform zoom full tail',
      '“分析波形”在已应用映射的当前 CSV 上读取全段原始采样的统计、近零尾段和门极翻转，向 Agent 请求拟合前检查。检测到可疑信号后打开问题分析，可另选同工况健康参考；也可回到单记录视图进入参数辨识。检查不会提交训练，不需要已有辨识结果。全段清除缩放；末10周期按当前波形终点和使用的开关频率显示末段。拖动框选放大、双击还原，悬停显示读数。青色为测量、橙色虚线为预测，横轴ms，电流A、电压V。导入后显示电流和电压；若映射了实际门极 PWM，第三张图按 0/1 阶梯显示实测门极，与前两张图同步缩放。显示波形会抽样，辨识使用完整所选数据；缩放不修改训练区间或重新计算。')
entry('result-library', '参数辨识结果卡片与历史结果下拉', 'results-card toggle-result-library result-library-menu result-library-list result-archive-note',
      '历史结果 下拉 已保存结果 snapshot result library',
      '标题旁下拉箭头展开/收起当前设备在本会话中的辨识记录，点击其他区域保持展开；列表内按Esc可收起。点击记录后收起列表并切换右侧查看的结果及其真值对照，不启动新计算，不把该结果配置自动覆盖到左侧。若后端完整结果过期，仍可显示持久摘要；缺少完整波形/诊断时应说明。', 'frontend/experiments.js')
entry('result-parameters', '预测电感、电容与负载电阻', 'result-l result-c result-r r-label result-badge result-notes',
      '预测电感 预测电容 负载 结果 标签 L C R parameters result badge',
      'L显示μH，C显示μF，R显示Ω。LC模式R是已知固定输入，不是预测；LCR才估计R。结果标签是应用规则判断，不是参数准确性的证明。需要真值对照、拟合/稳定性细项分别判断，不能仅凭绿色标签下结论。')
entry('truth', '参数真值对照与计算相对误差', 'truth-comparison truth-l truth-c truth-rl truth-cw truth-rc truth-esl truth-ron truth-r calculate-parameter-error parameter-error-values',
      '真实电感 真实电容 寄生参数真值 相对误差 truth relative error',
      '打开已完成的辨识结果。理想模型填写真实 L (μH) 和 C (μF)。非理想模型按此次结果的待辨识项提供输入框，包括弱可辨识项，可填写其中一项或多项。绕组电阻 rL、电容 ESR rC、开关导通电阻 Ron 和待估负载 R 用 Ω，绕组并联电容 Cw 用 pF，串联电感 ESL 用 nH。点击计算相对误差，逐项按 |估计值−真值|/真值×100% 对照。寄生参数真值为 0 时百分比无定义。真值随当前结果保存，仅用于拟合完成后的对照，修改后需重新计算。', 'frontend/truth-comparison.js')
entry('assessment', '留出误差与结果分项判断', 'validation rmse-i rmse-v result-assessment waveform-assessment solver-assessment-label training-assessment circuitfit-evidence accuracy-assessment',
      '波形拟合 求解情况 多起点 训练稳定性 参数准确性 留出 RMSE NRMSE assessment solver validation',
      '留出电流RMSE单位A、电压RMSE单位V，是预测对同记录后段测量的偏差。CircuitFit 的“求解情况”显示选中的优化起点和达到相近训练误差的起点数。至少两个独立起点达到相近训练误差时，可比较这些解的 L、C 相对极差（极差除以均值）。PANN 单独显示训练稳定性。波形拟合门槛为5%，参数准确性还需真值对照。')
entry('training-evidence', '查看训练稳定性依据', 'training-evidence training-evidence-list',
      '训练稳定性 依据 收敛 two-window stability evidence',
      '展开读取该结果记录的规则与训练证据。当前two-window-stability-v2比较前后各20轮平均损失及最近20轮参数波动，连续通过3次才确认；最早第42轮，预热不计。稳定是经验判据，不是数学证明或参数准确证明；历史版本按原记录解释，缺证据不猜测。')
entry('measurement', '噪声与残差诊断 / 需复核的触发原因 / 计算条件', 'measurement-evidence measurement-evidence-list review-reasons diagnostics diagnostic-text',
      '噪声 残差 复核 触发原因 计算条件 诊断 noise residual diagnostics',
      '噪声与残差诊断给出测量/模型差异线索，训练局部噪声估计不是传感器标定，也不改变5%门槛。需复核原因列出当前结果实际触发项；查看计算条件与诊断展开详细记录。缺失旧记录不得编造原因；不能凭最优轮次恰好在末轮否定稳定性。')
entry('reference', '诊断对照与可选参考：干净 CSV', 'choose-diagnostic-reference diagnostic-reference-file diagnostic-reference-confirm diagnostic-reference-status',
      '干净参考 参考CSV 确认 初值交换 诊断对照 clean reference diagnostic controls',
      '可选上传干净参考CSV，与原数据须同列名、单位、时间网格；确认框声明同实验同工况、只去掉测量噪声，未确认不能用于参考对照。只用于评价，不参与训练，不替换主CSV。参考仅在当前后端缓存，刷新/过期需重选。简化模型的助手分析可尝试四组参数/初值交换，需匹配PANN结果与原CSV，不重新训练。')
entry('analyze', '让助手分析结果：本对话 / 新对话', 'ask-error analysis-menu analyze-here analyze-new',
      '让助手分析结果 在本对话中分析 新对话分析 analyze result',
      '让助手分析结果按钮展开/收起菜单，点击聊天区保持展开，菜单内按Esc可收起；在本对话中分析发送右侧显示结果的完整数值快照，包括刚完成的结果；新对话分析先保存原会话并携带该结果建立新会话再分析，原任务缓存过期仍可复制快照。分析范围以右侧选中结果为准，使用该次计算参数、映射与真值对照，不用左栏待提交配置。快照随任务保存，后端缓存丢失不要求重新辨识；缺少原始波形或训练轨迹时明确说明对应限制。旧版未携带快照的失败任务可重新点击此按钮提交。更换历史结果后分析对象随选中项变化；在主对话要求比较两次结果时，Agent 可从同源目录按名称、显示时间、序号或精确ID定位，再读取各自快照的参数、配置、误差和诊断。同名无法唯一定位时询问，不猜选；读取不自动切换右侧或启动辨识。需要完成结果且当前无冲突任务。')
entry('reports', '导出报告文件夹 / 分别下载 PDF 和 JSON', 'download-report report-downloads download-report-files report-pdf-link report-json-link report-location-dialog close-report-location confirm-report-files',
      '导出 报告 保存位置 下载 PDF JSON 文件夹 export report folder download',
      '导出当前选中辨识结果。浏览器支持目录选择时，选保存位置后生成同名文件夹、PDF与JSON。否则报告保存位置窗口说明限制，可确认分别下载同名两文件，不生成ZIP；具体下载位置由浏览器决定，可在浏览器设置开启下载前询问。关闭窗口取消此选择，不删除已有文件。PDF用于阅读，JSON保留结构化结果；不自动产生新的辨识。', 'frontend/report-files.js')
entry('settings', '连接设置：后端地址 / 保存并连接 / 关闭', 'open-settings settings-dialog settings-form close-settings api-url settings-status',
      '连接设置 后端地址 保存并连接 localhost 魔搭 创空间 ModelScope Studio server backend settings',
      '从魔搭创空间打开应用时默认连接该应用地址，本地启动时默认连接本机。GitHub Pages 提供私有魔搭创空间入口。登录有访问权限的魔搭账号后，在创空间中使用工作台。保存并连接会校验设置、连接服务并同步备份。切换后端前需清除当前数据，忙碌时禁止切换。关闭×只关窗口。PLECS 连接状态在连接器区域单独检查。')
entry('access-token', '应用访问口令 / 清除已记住的口令', 'access-token forget-access-token',
      '应用口令 访问口令 APIKey 密钥 token password forget',
      '填写后端APP_ACCESS_TOKEN，本地未配置可留空；不是DeepSeek API Key，后者仅在后端环境变量配置。保存后浏览器按后端地址记住口令；清除已记住口令仅删除当前浏览器对应后端凭据，不改服务器口令、不删除历史或恢复码。解释时不需要用户提供密钥内容。')
entry('plecs-path', 'PLECS 程序路径与电路模型文件夹', 'plecs-executable plecs-model-directory',
      'PLECS 路径 模型 文件夹 RPC executable model directory',
      '程序路径是本机PLECS可执行文件，用于需要时启动。模型文件夹用于递归搜索.plecs模型；本地后端也可按用户指令从该目录搜索并加载实验CSV。搜索CSV无需启动PLECS。操作模型时通过本机RPC端口1080；云端操作PLECS需本机连接器。文件名匹配不保证同电路同工况，歧义时应确认。')
entry('plecs-binding', '仿真结果自动辨识绑定', 'plecs-binding-model plecs-binding-current plecs-binding-voltage plecs-binding-pwm plecs-binding-l plecs-binding-c plecs-binding-confirmed plecs-binding-same',
      '绑定 模型文件名 电流输出端口 电压输出端口 PWM输出端口 电感参数键 电容参数键 binding output port',
      '模型文件名指定被绑定的PLECS模型；电流/电压填仿真回传通道号（从1起、最多64）。一个顶层Output可返回多路Probe信号。可让助手读取模型接线并按指令修改端口，改动后须重新确认，单位A/V；PWM端口可空，填写时须0/1状态。电感/电容参数键如L1.L、C1.C用于元件绑定。第一确认框核对物理量、单位、元件和辨识配置，第二框确认模型与数据同电路同工况。绑定只用于仿真对照自动重辨识，不改左栏设置；不猜测端口意义。')
entry('bridge', '本机连接器配对码 / 检查连接器状态', 'bridge-pair bridge-check bridge-instructions',
      '配对码 连接器 在线 离线 bridge pairing companion',
      '本地后端直接连接PLECS，无需配对；检查本机PLECS连接会探测RPC是否就绪。使用云端后端时，先保存后端和本机路径，再生成配对码，在本机按提示运行连接器。云端的检查按钮查询连接器配对及在线状态；重新配对会撤销旧连接器凭据。连接失败后可复制聊天里的 PowerShell 命令：云端连接器在本机项目目录启动；本机 RPC 检查验证端口 1080 返回的 PLECS 方法列表。在 PLECS pairing token: 提示处输入当前会话的配对码。私有魔搭创空间若提示 ModelScope SDK token for …，核对创空间 API 域名，在本机终端输入可访问该空间的魔搭账号的 SDK 访问令牌。看到 PLECS companion connected. 后保持终端打开，再点检查连接器状态。', 'frontend/agent-harness.js')
entry('sync-code', '同步恢复码与复制', 'sync-code copy-sync-code',
      '同步恢复码 复制 换浏览器 找回 backup recovery code',
      '自动生成并保存的64位十六进制码，用于访问对应后端备份；复制按钮只复制到剪贴板。换浏览器或清空本地后，在同一后端填入原码并保存连接才能找回仍存在的后端副本。保管好且不要分享；不是DeepSeek密钥或连接器配对码。备份没有完成或服务器数据丢失时恢复码不能凭空还原数据。')
entry('message-evidence', '回答下方工具、来源与证据面板', '',
      '误差假设与证据 仿真重新辨识与误差比较 PLECS对比实验记录 诊断对照执行记录 多次实验一致性依据 来源 工具记录',
      '回答下方按实际返回内容展示工具执行记录、误差假设、仿真对比、诊断对照和多次实验一致性依据；展开查看证据。工具已执行不代表假设已证实，历史摘要不代表新计算，缺证据应明确。知识来源标签和费用栏不在回答下方展示。新回复、历史回复与任务预览隐藏内部知识库引用标记及仅列出这些标记的依据列、来源清单；主对话以自然语言说明状态，不附加程序字段转储，前端隐藏括号内 identification_enabled、controller_confirmed、result_loaded 的布尔赋值。实际分析理由、单位、公式、条件、普通网页链接与代码示例保留；明确要求的调试字段在代码块中给出。需要用户确认、补充或操作的内容必须在主回复中逐项反馈，不只放在任务进度中；加载数据并进入辨识后的回执根据实际应用状态列出列与单位映射、实验设置及后续操作，已应用项不重复要求应用，不自动启动辨识。Agent 启动前必须有用户明确选择的PWM来源和计算方法；未选时在主对话询问缺失项，不能使用默认值训练。电路或参考数据确认不能代替方法及来源选择；已明确选择且设置未变化时无需重复询问，多次计划也须覆盖全部组合。原始回答、来源与预算元数据仍保存，会话检索的原文查看入口保留。')
entry('project-links', 'Buck Lab 标志、实验工作台与项目来源链接', 'source-link',
      '标志 首页 导航 项目来源 Inspired by PE-GPT source link',
      'Buck Lab标志链接当前站点首页，实验工作台是当前导航标签；左栏页脚的 Inspired by PE-GPT 打开参考项目仓库，连接设置中的本项目源码链接打开工作台源码仓库，不执行分析或保存报告。')

entry('parasitics', '基本信息：电感与电容寄生电阻',
      'include-parasitics full-stage-inputs full-stage-results stage-l stage-cw stage-c stage-esl stage-ron parasitic-settings inductor-resistance capacitor-esr parasitic-error circuit-inductor-resistance circuit-capacitor-esr',
      '内阻 寄生 电阻 绕组 ESR 理想 非理想 resistance winding capacitor parasitic',
      '选择非理想功率级后进入七参数模式。主电感 L（µH）、绕组电阻 rL（Ω）、绕组并联电容 Cw（pF）、输出电容 C（µF）、ESR（Ω）、ESL（nH）和开关 Ron（Ω）分别留空估计、正数固定、0 忽略。使用模型闭环或实测 PWM 回放，波形灵敏度不足时结果标记为弱可辨识。理想模式下，计算rL=rC=0且电路图显示0。单位Ω，范围0～1000。LC/LCR模式开启后两项必须显式填写，0为固定零电阻。LC_RL_RC自动开启，每项正数固定，空白估计、0忽略该项；负数或非有限值拒绝。联合结果展示rL/rC及固定或估计状态。电路图在电感、电容各串联一个电阻，开启后可点击修改并同步左栏。关闭时保留输入草稿但计算按0；历史会话保存模型选择和数值。CSV电压对应输出端vo，ESR内部vC由模型换算。七参数模式提供 CircuitFit；完整非理想 PANN 要求实测门极、L 和 C 留空、已知负载 R，五项寄生可逐项固定或留空联合训练。')
