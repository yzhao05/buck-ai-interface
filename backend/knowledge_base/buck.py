"""Original equation notes derived from the inspected PLECS connections and KCL/KVL.

Reference parameters are model definitions, never estimates for an uploaded CSV.
The numerical identification implementation is unchanged by this corpus.
"""

from ..buck_knowledge_calculations import calculation_specs_for

SOURCES = {
    "local-buck-calculations": {"title": "Buck 稳态工况数值核验（Python）", "path": "backend/buck_knowledge_calculations.py", "url": None},
    "full-stage-pann": {"title": "完整非理想 PANN 的实测门极回放与联合参数优化", "path": "backend/pann_full_stage.py", "url": None},
    "full-stage-gate": {"title": "联合训练中实测门极翻转时刻的处理", "path": "backend/pann_gate_timing.py", "url": None},
    "full-stage-fit": {"title": "七参数开关电路拟合与可辨识性检查", "path": "backend/full_stage.py", "url": None},
    "local-plecs": {"title": "本地 PLECS 模型连接与参数证据", "path": "backend/knowledge_base/model_evidence.json", "url": None},
    "local-fitter": {"title": "本项目积分辨识与连续前向验证实现", "path": "backend/identification.py", "url": None},
    "local-parasitics": {"title": "已知寄生电阻与含 ESR 的 C/R 回归", "path": "backend/parasitics.py", "url": None},
    "local-pann-parasitics": {"title": "含寄生电阻的 PANN 递推实现", "path": "backend/pann_parasitics.py", "url": None},
    "local-controller": {"title": "RC 控制器与含寄生电阻的闭环验证", "path": "backend/controller.py", "url": None},
    "plecs-demo": {"title": "Plexim: Buck Converter with Parameter Sweep", "url": "https://docs.plexim.com/plecs-demos/power-supplies/buck-converter-with-parameter-sweep/"},
    "plecs-opamp": {"title": "Plexim: finite-gain Op-Amp", "url": "https://docs.plexim.com/plecs/latest/components-by-category/opamp/"},
    "ti-buck": {"title": "TI SLVA057: Understanding Buck Power Stages", "url": "https://www.ti.com/lit/an/slva057/slva057.pdf"},
    "ti-sizing": {"title": "TI SLVA477: Basic Calculation of a Buck Converter's Power Stage", "url": "https://www.ti.com/lit/an/slva477b/slva477b.pdf"},
    "ti-ripple": {"title": "TI SSZT293: Understanding and Managing Buck Regulator Output Ripple", "url": "https://www.ti.com/document-viewer/lit/html/SSZT293/GUID-40660B2C-4732-478A-ACA5-867F055B0D09"},
    "infineon-loss": {"title": "Infineon: Designing with power MOSFETs", "url": "https://www.infineon.com/assets/row/public/documents/24/42/infineon-designing-with-power-mosfets-applicationnotes-en.pdf"},
    "pe-gpt": {"title": "PE-GPT：文档分块、检索与工具协作参考", "url": "https://github.com/XinzeLee/PE-GPT"},
}


def entry(key, title, tags, scope, equations, explanation, source_ids):
    doc = {"id": key, "title": title, "tags": tags, "kind": "formula", "url": None,
            "scope": scope, "equations": equations.strip(), "explanation": explanation.strip(),
            "references": [SOURCES[s] for s in source_ids],
            "content": f"[{key}] {title}\n适用条件：{scope}\n公式：\n{equations.strip()}\n说明：{explanation.strip()}"}
    calculations = calculation_specs_for(key, include_source=False)
    if calculations:
        doc['calculations'] = calculations
        doc['tags'] += ' ' + ' '.join(recipe['formula_id'] for recipe in calculations)
    return doc


FORMULA_DOCUMENTS = [
entry("buck-map", "Buck 电路与公式总览 / Circuit map",
      "总览 全部 所有 电路 功率 控制 公式 overview all equations circuit topology",
      "本项目知识范围是已检查的非同步 Buck 及其模拟电压控制网络，不覆盖任意 Buck 拓扑。",
      """功率级：Vin → T1 → 开关节点 → L1 → vo；D1 从地续流到开关节点。
vo 对地连接 C1、固定负载 R，以及经 S1 接入的 R5。
控制级：vo—R1—va—(R2 || C2)—vm；vm—R4—地；vm—C3—vb—R3—vop。
运放：正输入 Vref，负输入 vm，输出 vop；vop → Gain → Saturation → PWM → T1。
完整状态：x = [iL, vo, x2, x3]^T，x2=va-vm，x3=vb-vm。
简化模型实测 PWM 模式：功率级状态 x_p = [iL, vo]^T，以实测 q(t) 驱动，忽略反馈取样支路。
已知控制器重建模式：训练段重建 q(t) 与 isense，固定已知 R 辨识 L/C；验证联立完整四状态自主运行。""",
      """功率公式包括开关分段、CCM/DCM、稳态、纹波、应力、寄生、平均模型和小信号；控制公式包括有限增益运放 KCL、补偿网络、PWM、限幅、闭环及离散扩展；辨识公式包括积分回归与验证指标。
Case16A/B 使用上述闭环网络；独立的 Case17 固定占空比模型删除了反馈和切换负载。知识库中的模型值只能解释明确指定的参考模型，不能当作新 CSV 的辨识结果。
简化模型提供抗噪加权积分与 PANN。七参数功率级支持开关电路波形拟合和实测门极 PANN，见 buck-nonideal。简化模型的控制器重建须先确认接线、参数、时钟与初态，不辨识控制器参数。""",
      ["local-plecs", "plecs-demo", "pe-gpt"]),
entry("buck-symbols", "符号、单位与电流方向 / Symbols and units",
      "符号 单位 定义 方向 symbols units definitions lcr esr",
      "下文采用 SI；q 表示瞬时门极，d 表示周期占空比，s 表示拉普拉斯变量。",
      """Vin, vo, vC, va, vb, vm, vop, Vref：V；iL, io, iC, isense：A。
L=L1：H；C=C1：F；Rload、R1…R5、rL、rC、Ron：Ω。
fs：Hz；Ts=1/fs：s；d=ton/Ts：无量纲；q∈{0,1}。
io=vo/Rload；iC=iL-io-isense；isense=(vo-va)/R1。
g1=1/R1，g3=1/R3，g4=1/R4：S；A：运放开环增益。
1 μH=10^-6 H；1 μF=10^-6 F；1 nF=10^-9 F；1 kHz=10^3 Hz。""",
      "Rload 是功率负载；rC 是电容 ESR；rL 是绕组电阻；R1～R4 是反馈补偿电阻。它们不能统称同一个 R。vo 为输出端电压，只有理想电容无 ESR 时才等于储能电容电压 vC。",
      ["local-plecs", "local-fitter"]),
entry("buck-reference-values", "PLECS 参考工况与初值 / Model definitions",
      "参数 初值 case16 case16a case16b case17 nominal initial conditions reference values",
      "本条数值仅属于原参数扫描模型、Case16A/B 和 Case17。非理想七参数模型的器件值以当前用户输入或本次辨识结果为准。",
      """原参数扫描模型：Vin=28 V，varL=40 μH，C1=500 μF，R=6 Ω，varR=1 Ω，fs=100 kHz。
Case16A：L=60 μH，C1=500 μF；Case16B：L=40 μH，C1=750 μF。
原模型与 Case16：R1=11 kΩ，R2=85 kΩ，R3=120 kΩ，R4=47 kΩ；C2=1.1 nF，C3=2.7 nF。
A=10^6，Vref=5 V，Gain=0.25 V^-1，dmin=0.1，dmax=0.9。
iL(0)=0 A，vo(0)=12 V，x2(0)=x3(0)=0 V；总时长 2 ms，负载切换 tstep=1 ms。
独立 Case17 基准：Vin=28 V，L=50 μH，C1=1000 μF，Rload=3 Ω，fs=20 kHz，d=0.22，iL(0)=vo(0)=0，总时长 10 ms。""",
      "原文件中的初始化命令仅对应普通运行；参数扫描脚本可能覆盖 varL/varR。若重新导出的模型与证据快照不同，需要重新检查。Case17 与 Case16 不能混用控制电路、频率、初值或负载设定。",
      ["local-plecs"]),
entry("buck-switch-states", "功率级开关分段微分方程 / Switching states",
      "导通 关断 二极管 续流 开关 微分 状态 功率 方程 on off diode switching ode power",
      "理想非同步 Buck，Vin>vo≥0；iL 方向由开关节点流向输出。控制支路存在时保留 isense。",
      """T1 导通 q=1：vL=Vin-vo，diL/dt=(Vin-vo)/L。
T1 关断且 D1 续流 q=0,iL>0：vL=-vo，diL/dt=-vo/L。
两种有电感电流的区间：C dvo/dt = iL-vo/Rload-isense。
关断且 iL=0 的 DCM 区间：diL/dt=0，C dvo/dt=-vo/Rload-isense。
无反馈取电时，零电流区 vo(t)=vo(t0) exp[-(t-t0)/(Rload C)]。""",
      "不能在二极管已经截止时继续用 diL/dt=-vo/L 得到负电流。同步 Buck 的负电流、反向功率和 Vin<vo 等工况不属于该单向简化模型。网页实测 PWM 模式的两状态模型取 isense=0；已确认默认图接线与当前参数的控制器重建模式计入 isense，仅支持固定已知 R 的 L/C 辨识。",
      ["local-plecs", "local-fitter", "ti-buck"]),
entry("buck-load-step", "负载跳变与反馈取电 / Load switching",
      "负载 跳变 突变 并联 r5 s1 1ms load step parallel sensing",
      "原参数扫描模型和 Case16A/B；R5=varR>0，S1 由 Step 控制。",
      """u_load(t)=0 (t<1 ms)，u_load(t)=1 (t≥1 ms)。
Gload(t)=1/R + u_load(t)/R5，Rload(t)=1/Gload(t)。
R=6 Ω、R5=1 Ω 时：Rbefore=6 Ω，Rafter=6/7 Ω≈0.857143 Ω。
io(t)=Gload(t) vo(t)，isense=(vo-va)/R1。
在理想 C1 上，vo 连续；电感电流 iL 连续。
Δ(dvo/dt)|step = -vo(tstep) ΔGload/C，条件是其他状态与 isense 在该时刻连续。""",
      "负载突变不能把全段当作单一恒定 R 辨识。应分别选择切换前后区间；当前网页默认示例 0～0.8 ms。若扫描脚本令 varR=0，属于理想短路情形，不能代入 1/R5，需按电路约束单独处理。",
      ["local-plecs"]),
entry("buck-ccm-steady", "CCM 稳态与变换比 / Steady-state conversion",
      "稳态 占空比 变换比 平衡 输出 平均 ccm duty steady conversion balance",
      "周期稳态、连续导通、理想功率器件、输出纹波相对小。",
      """∫_0^Ts vL dt=0；∫_0^Ts iC dt=0。
d(Vin-Vo)+(1-d)(-Vo)=0 ⇒ Vo=d Vin。
IL=Vo/Rload+Isense；无取电近似 IL=Io=Vo/Rload。
Iin≈d IL，Pin=Vin Iin，Pout=Vo^2/Rload。
理想且不计反馈耗能：Pin=Pout，η=Pout/Pin=1。""",
      "Vo=dVin 不适用于未稳态启动波形或 DCM。闭环 d 随输出误差变化；不能用初始 12 V 当稳态目标。反馈取电和控制器辅助电源需明确功率边界，不能无条件把总效率设为 100%。\n可调用 calculate_buck_knowledge 核对实测输出与导通区间；read_knowledge 返回参数、单位、调用示例和 Python 源码。区分实际门极占空比与指令占空比。",
      ["local-plecs", "ti-buck", "local-buck-calculations"]),
entry("buck-ripple-sizing", "电感、电容纹波与选值 / Ripple and sizing",
      "纹波 选型 选值 电感 电容 容量 ESR ESL 尖峰 三角波 方波 阶跃 ripple sizing delta inductance capacitance spikes triangular waveform",
      "理想 CCM 周期稳态、近似三角电感电流，忽略控制支路的高频负载变化。",
      """ΔiL,pp=(Vin-Vo)d/(L fs)=Vo(1-d)/(L fs)。
IL,pk=Io+ΔiL,pp/2；IL,min=Io-ΔiL,pp/2。
L≥(Vin-Vo)d/(fs ΔiL,allowed)，需对输入范围逐点检查最大纹波。
Δvo,C,pp≈ΔiL,pp/(8 fs C)；Δvo,ESR,pp≈rC ΔiL,pp。
保守纹波预算：Δvo,pp≲ΔiL,pp/(8 fs C)+rC ΔiL,pp。
C≥ΔiL,pp/[8 fs(Δvo,allowed-rC ΔiL,pp)]，分母必须>0。
负载阶跃初期 Δvo≈-ΔIo Δt/C；ESR 引起额外瞬时端电压变化约 -rC ΔIo。""",
      """稳态纹波与负载阶跃必须分开分析。CCM、负载电流近似恒定时，iC≈iL-Io 是连续三角波；vESR=rC iC 因而也是连续三角波，不在每个开关沿产生方波或瞬时跳变。
储能电容分量满足 dvC/dt=iC/C，三角电流积分得到分段抛物线（外观近似正弦）；ESL 分量 vESL=ESL·diC/dt 在理想分段恒定电流斜率下呈方波。开关边沿尖峰还可能来自寄生电容耦合的快速电流与 ESL，不能凭尖峰判定 ESR 增大。以上分量区分参考 TI SSZT293。
负载电流突然增加 ΔIo 时，iL 瞬间连续而 iC 跳变，才会产生约 -rC ΔIo 的 ESR 电压阶跃；随后短时间的容性压降约 -ΔIo Δt/C。不要将这一瞬态结论搬到周期稳态开关纹波。
电容和 ESR 纹波一般不同时达到峰值，直接相加是预算近似，不是精确波形等式。还需容差、直流偏置、温度、饱和及纹波额定值；阶跃近似仅适用于控制器尚未补偿、iL 近似不变的短时间。波形诊断需核对测量带宽与探头接地，不能仅凭一个峰峰值识别 C 或 ESR。""",
      ["ti-sizing", "ti-ripple", "local-plecs"]),
entry("buck-dcm", "DCM 变换比与 CCM 边界 / Discontinuous conduction",
      "dcm ccm bcm 断续 连续 临界 边界 轻载 电阻 开关频率 零电流区间 比例 时长 conduction boundary critical resistance switching frequency zero-current fraction duration scaling",
      "理想非同步 Buck、固定 d、周期稳态、输出近似恒压、无反馈支路负载。",
      """临界 Io,crit=ΔiL,pp/2；Lcrit=Rload(1-d)/(2 fs)。
CCM：L>Lcrit；边界 L=Lcrit；DCM：L<Lcrit（给定稳态 d、Rload）。
定义 M=Vo/Vin，K=2 L fs/Rload，δ 为二极管续流占空比。
Ipk=(Vin-Vo)d/(L fs)，δ=d(1-M)/M。
Io=Ipk(d+δ)/2；K M^2=d^2(1-M)。
M=2/[1+sqrt(1+4K/d^2)]，且 d+δ=d/M<1。
第三段比例=1-d-δ；边界 K=1-d，M=d。""",
      "不能在 DCM 直接使用 M=d；边界公式含实际负载，不是仅凭电感大小判断。反馈支路或恒功率负载存在时应使用其电流模型重新推导。\n可调用 calculate_buck_knowledge 比较电阻或开关频率改变前后的工况，或核对导通区间。read_knowledge 返回参数、单位、调用示例和 Python 源码。题目只给变化倍数时，将示例计算值与实测量分开说明。",
      ["ti-buck", "local-buck-calculations"]),
entry("buck-rms-stress", "电流 RMS、器件应力与储能 / Electrical stress",
      "rms 应力 峰值 有效值 能量 输入电容 mosfet diode stress energy",
      "理想 CCM，iL 在 Io±Δi/2 之间线性变化，忽略 isense。",
      """IL,rms=sqrt(Io^2+Δi^2/12)，ICout,rms=Δi/sqrt(12)。
IT1,avg=d Io；IT1,rms=sqrt[d(Io^2+Δi^2/12)]。
ID1,avg=(1-d)Io；ID1,rms=sqrt[(1-d)(Io^2+Δi^2/12)]。
Icin,rms≈sqrt[d(1-d)Io^2+d Δi^2/12]（上游只供平均输入电流）。
开关关断电压、二极管反压理想值约 Vin；峰值电流约 Io+Δi/2。
EL=L iL^2/2；EC=C vC^2/2。""",
      "实际电压尖峰还取决于寄生电感、布局、结电容和反向恢复。额定值要覆盖瞬态；RMS 不能简单用平均值代替。这里只给电应力，不能由此直接算剩余寿命。",
      ["ti-sizing", "infineon-loss"]),
entry("buck-nonideal", "非理想 Buck 接线、绕组寄生电容与输出 ESL / Nonideal power stage",
      "esr esl dcr 寄生 绕组 电容 电感 内阻 压降 非理想模型 体二极管 自谐振 cw ron vf parasitic nonideal winding buck_with_parasitics",
      "buck_with_parasitics.plecs 的七参数模式 FULL_STAGE 从模型上电初态按固定内部步长运行，使用 CSV 的绕组电流与输出端电压拟合 L、rL、Cw、C、rC、ESL、Ron，负载固定。CircuitFit 逐项留空估计、正数固定、0 忽略。PANN 需要实测门极且 L、C 留空，寄生项可分别固定或留空估计。CircuitFit 中 L=0 对应短接理想绕组，C=0 对应断开输出电容支路。低带宽数据可能无法分离小寄生量。",
      """SW 到 vo 有两条并联支路：L1（主电感 L）与 R6（绕组电阻 rL）串联；C4（绕组电容 Cw）跨接在整条串联支路两端。
vo 经 L2（电容串联电感 ESL）、R7（电容串联电阻 rC）和 C1（输出电容 C）串联回地。D2 的阳极接 SW、阴极接 Vin，D1 的阳极接地、阴极接 SW。
取 vW=vSW−vo，绕组支路电流 iL 从 SW 流向 vo，则 vW=L1·diL/dt+rL·iL，iCw=Cw·dvW/dt。
输出电解支路电流 iC 从 vo 流向地，则 iC=iL+iCw−vo/Rload−isense，vo=vC+rC·iC+ESL·diC/dt，C1·dvC/dt=iC。
忽略 Cw 与 ESL 后的简化方程：vo=vC+rC iC，C dvC/dt=iC，iC=iL-vo/Rload-isense。
若 isense=0：vo=(vC+rC iL)/(1+rC/Rload)。
完整模型导通时，通道电流与体二极管电流之和满足开关节点 KCL；体二极管截止时，vSW=Vin−Ron·(iL+iCw)。忽略 Cw 时，L diL/dt=Vin-vo-(rL+Ron)iL。
续流：L diL/dt=-vo-Vf-(rL+rD)iL。
CCM 小纹波稳态：Vo≈d Vin-(1-d)Vf-Io[rL+d Ron+(1-d)rD]。
理想与非理想参数不可混同：Rload≠rL≠rC。""",
      """T1 是 MOS 开关，Ron 表示其导通电阻，D2 模拟体二极管，D1 提供续流路径。开关 S1 受阶跃信号控制，将附加负载 varR 并入输出端。输出取样电流参与端口 KCL。取样节点经并联 RC 接入反相端，运放输出经串联 RC 反馈到反相端，同相端接基准。运放输出经增益、限幅后与锯齿载波比较。CircuitFit 自动模式优先回放已映射的实测门极，缺少门极列时使用预测端电压驱动闭环。用户也可显式选择门极回放或模型闭环。完整非理想 PANN 的自动模式从上电时刻回放实测门极。
绕组与 ESL 电流、绕组跨端电压、输出及补偿电容电压均取模型中各自的上电状态。绕组电容的参考方向为 SW 到输出端。选定内部时钟后，在整个预测区间保持固定，截取中段时先传播上电历史，留出段连续运行。尚未辨识的空白项标为待辨识；负载切换时刻以当前实验记录为准。
闭环模式仅辨识 L、C 时，固定负载与其余五项，从上电 t=0 开始的训练记录中取首个开关周期的前四分之一。这段至少有五个样本且短于训练段时，先根据绕组电流与负载端电压估计 L、C 初值，再对完整训练段拟合。若该候选未达到很小的训练残差，同时尝试默认初值，按完整训练段代价选取成功解。截取中段、样本不足或启动估计失败时使用默认初值。后段留出用于独立于选初值的波形评分。诊断字段 lc_initialization_used 记录实际采用的起点。
闭环逐项辨识时，只留空一个待估器件参数，固定其余六项和负载。单项拟合同样尝试上电瞬态初值，再用完整训练段优化。绕组电容与输出 ESL 还保留谐振初值候选。initialization_used 记录实际采用的起点，weak_parameters 给出需要结合带宽或灵敏度复核的参数。各项单独拟合成功不能证明多个未知项可联合分离。
闭环同时估计 L、C 和至少一项寄生参数时，从两组不同器件初值出发。若训练记录始于上电时刻且样本足够，依次用前 0.25、1、2 个开关周期的绕组电流和端电压联合更新全部待估参数。这样可以在开关边沿的偏移累积前利用启动瞬态。每组候选都从上电起回放完整训练段，以按时间加权、按通道幅度归一化的电流和电压残差选解。没有可用启动窗口时直接拟合完整训练段，候选的全段误差较大时还会尝试全段优化。后段留出仅用于验证。multistart 中的 startup_windows_s、sensitivity_window_end_s 和 parameter_span_pct 分别记录启动窗口、获选解计算灵敏度的时刻上限和近优解的参数离散程度。
CircuitFit 回放实测门极时，从训练段时间戳选择回放步长。当所有时间戳对齐到默认步长的一半、且含相邻默认刻度之间的样点时，计算步长减半。其余情况下采用默认步长。留出段沿用训练步长。
CircuitFit 回放实测门极且 L、C 均未知时，可为待估器件填写搜索范围内的正数初值。程序另外采用默认量级、不同寄生初值和训练波形积分给出的 L/C 起点交叉拟合。积分初值不可用时改用预设比例。必要时独立改变绕组寄生电容 Cw 或电容 ESL 起点再拟合。优化使用时间网格与开关边沿附近的样本，收敛候选在每一行原始训练样本上计算归一化加权残差并按此选解。observations 为优化行数，scoring_observations 为评分行数。留出段只用于检验连续预测。
闭环和实测门极的多初值诊断 multistart 都记录各起点的训练误差。至少两个不同起点达到相近的训练误差时，parameter_span_pct 给出这些解中每个待估器件的极差占均值的百分比。超过 5% 的器件列入 weak_parameters，L 和 C 的相对极差均不超过 5% 时记为 lc_consensus。参数真实误差需另有真值验证。
完整非理想 PANN 从上电状态回放实测 T1 门极。只辨识 L、C 时沿用加权积分初值和 Adam。联同寄生项辨识时，使用训练段开关电平稳定区的绕组电压平衡估计 L、rL、Ron，并从端电压、输出支路电流及其电荷积分估计 C、rC。近似关系 vo ≈ vC(0) + Q/C + rC·iC 仅用于初值。记录从上电开始且有足够样本时，用前 1.5 个开关周期的波形校准未知 Cw、ESL。随后用完整开关方程的中心差分灵敏度和阻尼 Gauss–Newton 更新全部待估参数的对数，仅接受能降低训练段电流、电压归一化时间加权平方误差的候选。负载和已填写的寄生项固定。轮数是上限，参数在浮点精度下无法继续移动时记录实际轮数和停止原因。
门极翻转区间宽于内部时钟时，联合训练仅用训练段相邻同电平的绕组电流斜率约束边沿时刻。两侧拟合不一致时沿用记录时刻。留出段沿训练末状态继续回放 CSV 门极，不用留出电流、电压修正门极。使用保留开关沿原始时刻的 CSV 可以独立复核留出波形。
简化模式的积分与 PANN 方程见 buck-parasitics-integral 和 buck-parasitics-pann。有反馈取电时需联立输出端 KCL。Vf、rD 用于考虑二极管压降的解析扩展，七参数拟合采用理想二极管钳位。""",
      ["full-stage-fit", "full-stage-pann", "full-stage-gate", "local-plecs", "ti-buck"]),
entry("buck-loss-thermal", "损耗、温升与寿命边界 / Loss and thermal estimates",
      "损耗 效率 温升 热 mosfet 栅极 铜损 铁损 loss thermal efficiency lifetime",
      "硬件扩展知识，需要真实器件和热边界；不是原理想 PLECS 仿真的已有输出。",
      """Pcond,T1=Ron(Tj) IT1,rms^2；Pdiode≈Vf ID,avg+rD ID,rms^2。
Pcu≈rL(T) IL,rms^2；Pcap≈ESR(f,T) IC,rms^2。
Psw=fs(Eon+Eoff)；粗略重叠估计 Psw≈0.5 Vin Isw(tr+tf) fs。
Pgate≈Qg Vdrive fs（主要属于驱动供电损耗，不全是 MOSFET 芯片热损耗）。
Ptotal=各不重复损耗之和；η=Pout/(Pout+Ptotal)。
稳态 Tj≈Ta+Pdevice RθJA，或 Tj≈Tc+Pdevice RθJC；单阶跃 ΔTj(t)=Pstep Zθ(t)。
若特定材料支持 Steinmetz 模型：Pcore=k f^α Bpk^β Vcore；参数和波形适用域必须来自该磁材。
仅在厂商允许时 Llife=Lref·2^[(Tref-Thot)/10]；不具备通用剩余寿命含义。""",
      "开关能量应按实际电流、电压、栅阻和温度校正，避免把已包含的 Coss/恢复能量重复计入。RθJA 与安装条件有关，不能与 RθJC 混用。非正弦磁通需要相应损耗模型。电容寿命还需要系列、热点温度、额定寿命及历史，不能由 C 漂移或短时波形直接推断年数。",
      ["infineon-loss"]),
entry("buck-average", "功率级平均状态空间 / Averaged state space",
      "平均 状态空间 矩阵 averaged state space matrix",
      "CCM、平均频率远低于 fs、恒定 Rload、理想功率级，暂忽略反馈取电。",
      """x=[iL,vo]^T；dx/dt=Ap x+Bp d Vin。
Ap=[[0,-1/L],[1/C,-1/(Rload C)]]，Bp=[1/L,0]^T。
稳态 x0=[D Vin/Rload,D Vin]^T。
小信号：d(x_hat)/dt=Ap x_hat+[Vin/L,0]^T d_hat+[D/L,0]^T vin_hat-[0,1/C]^T idist_hat。""",
      "idist 是额外从输出抽走的扰动电流，区别于已在 Ap 中的电阻负载电流。DCM、限幅、大信号启动、切换频率附近不能直接使用此线性模型。",
      ["local-plecs", "ti-buck"]),
entry("buck-transfer", "功率级传递函数、极点与阻尼 / Plant transfer functions",
      "传递函数 小信号 极点 阻尼 谐振 bode transfer poles damping resonance gvd",
      "理想 CCM、小信号、固定负载、忽略取电，零初始扰动。",
      """Den(s)=L C s^2+(L/Rload)s+1。
Gvd(s)=vo_hat/d_hat=Vin/Den(s)；Gvg(s)=vo_hat/vin_hat=D/Den(s)。
Zout(s)=-vo_hat/idist_hat=L s/Den(s)。
ω0=1/sqrt(L C)，f0=ω0/(2π)，Q=Rload sqrt(C/L)，ζ=1/(2Q)。
p1,2=-1/(2 Rload C) ± sqrt[(1/(2 Rload C))^2-1/(L C)]。
仅加入电容 ESR rC 时：Gvd(s)=Vin(1+s rC C)/[1+s(L/Rload+rC C)+s^2 L C(1+rC/Rload)]。
ESR 零点 ωz,ESR=1/(rC C)。""",
      "上述 ESR 公式未包含 rL/Ron/Vf/控制支路。完整闭环需要联立四状态或其线性化；不能仅由这两个功率级极点判定闭环稳定。",
      ["local-plecs", "ti-buck"]),
entry("buck-controller-kcl", "实际 R1–R4、C2/C3 控制电路 KCL / Analog network",
      "控制电路 运放 补偿 r1 r2 r3 r4 c2 c3 节点 kcl analog opamp controller",
      "按本地 .plecs 的连接关系推导；理想无限输入阻抗、有限开环增益 A，无运放带宽/压摆率/电源轨限幅模型。",
      """定义：x2=va-vm，x3=vb-vm，vop=A(Vref-vm)。
节点 va： (vo-va)/R1 = x2/R2 + C2 dx2/dt。
节点 vb： (vop-vb)/R3 = C3 dx3/dt。
节点 vm： x2/R2+C2 dx2/dt+C3 dx3/dt=vm/R4。
令 Δ=g1+g4+(A+1)g3：
vm=[g1(vo-x2)+g3(A Vref-x3)]/Δ。
va=vm+x2，vb=vm+x3；isense=g1(vo-vm-x2)。
dx2/dt=[isense-x2/R2]/C2。
dx3/dt=[vop-vm-x3]/(R3 C3)。""",
      "这不是随意设置 Kp/Ki/Kd 的数字 PID。R2 与 C2 并联；R3 与 C3 串联反馈；R4 接反相节点到地。有限 A 必须保留，若直接强制 vm=Vref，会失去实际有限增益模型的信息。",
      ["local-plecs", "plecs-opamp"]),
entry("buck-controller-state", "完整闭环四状态方程与数值初值 / Closed-loop states",
      "闭环 四状态 初始状态 完整 状态 初值 autonomous closed loop initial state finite gain",
      "原模型/Case16 的理想元件网络；输入 Vin、Vref，负载开关 u_load。q 来自控制器，不来自测量。",
      """x=[iL,vo,x2,x3]^T。
vm=[g1(vo-x2)+g3(A Vref-x3)]/[g1+g4+(A+1)g3]。
vop=A/[g1+g4+(A+1)g3]·[Vref(g1+g4+g3)-g1(vo-x2)+g3 x3]。
isense=g1(vo-vm-x2)。
diL/dt=(q Vin-vo)/L（有电感电流区间；DCM 按分段约束）。
dvo/dt=[iL-Gload vo-isense]/C。
dx2/dt=[isense-x2/R2]/C2；dx3/dt=[vop-vm-x3]/(R3 C3)。
x(0)=[0 A,12 V,0 V,0 V]^T（原模型和 Case16 文件设定）。""",
      "vop 的第二个表达式与 A(Vref-vm) 代数等价，可减少大 A 下的消减误差。截取 CSV 中间时间窗时，x2/x3 一般不再为零，不能沿用全仿真初值。网页已知控制器重建模式仅在确认接线与默认图一致、参数与当前设置一致后启用：训练段电压驱动已知控制器重建 PWM 与 isense，固定 R 辨识 L/C，随后自主闭环验证；实测 PWM 模式仍使用两状态模型。知识层不会自动确认电路配置或切换计算器。",
      ["local-plecs", "plecs-opamp", "local-fitter"]),
entry("buck-controller-transfer", "实际模拟补偿器传递函数 / Compensator transfer",
      "补偿器 传递函数 pid 模拟 阻抗 zi zf gc compensator transfer analog filtered",
      "零初始小信号；Zi 从 vo 接到 vm，Zf 从 vop 接到 vm。A 为有限常数。",
      """Zi(s)=R1+R2/(1+s R2 C2)；Zf(s)=R3+1/(s C3)。
Yi=1/Zi，Yf=1/Zf；B(s)=Yi+g4+(A+1)Yf。
vop_hat=Gr,A(s) vref_hat-Gc,A(s) vo_hat。
Gc,A=A Yi/B；Gr,A=A(Yi+g4+Yf)/B。
A→∞：Gc=Zf/Zi=(1+s R3 C3)(1+s R2 C2)/{s C3(R1+R2)[1+s(R1||R2)C2]}。
A→∞：Gr=1+Gc+Zf/R4。
固定参考时 vop_hat=-Gc vo_hat；不能误写为正反馈。""",
      "理想补偿器可视为带高频滚降的模拟 PID 网络，但有限 A 下必须使用 Gc,A。参考通道 Gr 与输出反馈通道 Gc 不同，不能简单写成同一个 Gc(Vref-vo)。不要未经拓扑检查套用通用 Type-III 模板。",
      ["local-plecs", "plecs-opamp"]),
entry("buck-controller-poles", "补偿器零极点与等效 PID / Controller poles and zeros",
      "零点 极点 pid kp ki kd 微分 积分 补偿 bode zeros poles gains",
      "A→∞ 的 Zi/Zf 网络近似；仅用于理解该模拟补偿器的频率特征。",
      """τz1=R3 C3，τz2=R2 C2，τp=(R1||R2)C2，K=1/[C3(R1+R2)]。
Gc(s)=K(1+sτz1)(1+sτz2)/[s(1+sτp)]。
零点：s=-1/τz1、-1/τz2；极点：s=0、-1/τp。
本地元件值：fz1≈491.219 Hz，fz2≈1702.192 Hz，fp≈14855.493 Hz，K≈3858.025 s^-1。
等效形式 Gc=Ki/s+Kp+Kd s/(1+sτp)：
Ki=K；Kp=K(τz1+τz2-τp)；Kd=K(τz1τz2-τp(τz1+τz2-τp))。""",
      "等效系数由该 RC 网络代数分解得到，不代表 PLECS 存在独立 PID 控制块。该理想传函是两个零点、原点和一个有限极点，不应直接称作任意三极点 Type-III 网络。实际有限增益消除了理想积分器的无限直流增益，应回到 Gc,A 检查极低频。",
      ["local-plecs"]),
entry("buck-pwm", "增益、占空比限幅与 PWM / Modulation",
      "pwm 比较器 锯齿 占空比 限幅 gain saturation ramp comparator duty",
      "原模型/Case16：0～1 上升锯齿，fs=100 kHz；实际 Gate 仍应通过 Scope 导出。",
      """u=0.25 vop；d_cmd=min(0.9,max(0.1,u))。
r(t)=frac(fs t)，0≤r<1；q(t)=1 当 r(t)<d_cmd(t)，否则 q=0。
若每周期 d_cmd 近似恒定：ton≈d_cmd Ts，d_actual=(1/Ts)∫q(t)dt≈d_cmd。
未饱和小信号：d_hat=0.25 vop_hat；饱和区局部 dd_cmd/dvop=0。
更一般幅度 [Vr,min,Vr,max]：d≈(vc-Vr,min)/(Vr,max-Vr,min)，在允许区间截断。""",
      "连续模拟比较器中 d_cmd 可在周期内变化，此时 q 的实际脉宽不一定等于瞬时 d_cmd Ts。Operator=3 的比较方向结合连接与已核对的控制实现为 ramp<duty；相等时按比较器事件约定。限幅器限制 duty，不表示运放内部有供电轨限幅或抗积分饱和。",
      ["local-plecs"]),
entry("buck-control-dc", "闭环输出目标与直流误差 / DC setpoint",
      "目标 参考 5v 12v 15v 稳态 r4 直流 setpoint reference dc regulation",
      "CCM 稳态、反馈电容无直流电流、未进入 duty 限幅。原网络而非简单双电阻反馈分压。",
      """H0=R4/(R1+R2+R4)；vm=H0 Vo；isense=Vo/(R1+R2+R4)。
A→∞：Vo*=Vref/H0=Vref[1+(R1+R2)/R4]。
代入 Vref=5 V、R1+R2=96 kΩ、R4=47 kΩ：Vo*≈15.212766 V。
理想功率级加有限 A：Vo=(0.25 Vin A Vref)/(1+0.25 Vin A H0)。
稳态占空比 D=Vo/Vin；参考点需满足 0.1<D<0.9。""",
      "12 V 是 C1 初值，不是反馈目标；5 V 是运放正输入参考，也不是输出目标。约 15.21 V 是指定电路的理论设定值，不是当前 CSV 的测量值或辨识真值。实际损耗、DCM、限幅或元件变化时应重新求平衡。",
      ["local-plecs", "plecs-opamp"]),
entry("buck-loop", "闭环传函、反馈负载及稳定性 / Loop gain",
      "闭环 稳定 相位 裕度 交越 环路 传递函数 loop gain stability margin crossover bandwidth",
      "CCM、恒定负载、局部线性、PWM 未饱和；先给忽略取电的常用近似，再给包含控制取电的联立式。",
      """Km=0.25；T(s)=Km Gvd(s) Gc,A(s)。
忽略取电：vo_hat/vref_hat=Km Gvd Gr,A/(1+T)，vo_hat/vin_hat=Gvg/(1+T)。
vo_hat/idist_hat=-Zout/(1+T)。
包含取电：isense_hat=Yload,ctrl vo_hat+Yref,ctrl vref_hat。
Yload,ctrl=Yi(1-Yi/B)，Yref,ctrl=-Yi A Yf/B；B=Yi+g4+(A+1)Yf。
Dcl=1+Km Gvd Gc,A+Zout Yload,ctrl。
vo_hat/vref_hat=(Km Gvd Gr,A-Zout Yref,ctrl)/Dcl。
vo_hat/vin_hat=Gvg/Dcl；vo_hat/idist_hat=-Zout/Dcl。
|T(jωc)|=1 时 PM=180°+arg T(jωc)；arg T(jωπ)=-180° 时 GMdB=-20log10|T(jωπ)|。""",
      "包含取电时可以先把负载修正后的功率级写为 Gvd/(1+Zout Yload,ctrl)，再求环路裕度。频率须低于开关频率且远离未建模采样/延迟；有多个交越、右半平面极点、限幅或 DCM 时仅一个 PM 数字不足以证明稳定。没有扫频或计算工具结果时，不编造具体裕度。",
      ["local-plecs", "ti-buck"]),
entry("buck-discrete-control", "离散控制扩展与延迟 / Optional digital implementation",
      "离散 数字 pi pid 采样 延迟 积分饱和 digital discrete sampling antiwindup",
      "扩展设计知识；本地 PLECS 控制器是连续模拟 RC 网络，当前网页未实现数字控制器设计。",
      """数字 PI 示例：e[k]=vref[k]-H vo[k]。
ξ[k+1]=ξ[k]+Tctrl e[k]；u_raw[k]=Kp e[k]+Ki ξ[k]；d[k]=clip(u_raw[k],dmin,dmax)。
反算抗饱和示例：ξ[k+1]=ξ[k]+Tctrl{e[k]+Kaw[d[k]-u_raw[k]]}。
后向差分 PID 增量式：u[k]=u[k-1]+Kp(e[k]-e[k-1])+Ki Tctrl e[k]+Kd/Tctrl·(e[k]-2e[k-1]+e[k-2])。
零阶保持离散化：Ad=exp(Ap Tctrl)，Bd=∫_0^Tctrl exp(Ap τ) Bp dτ。
纯延迟：Gdelay(s)=exp(-s Td)，在 ω 下贡献相位 -ω Td rad。""",
      "这些公式是选定实现的例子，不是原模型的事实。Kaw 的单位随积分状态定义改变；微分项需滤波、采样周期需独立于仿真步长。不可把数字 PI 的 Kp/Ki 直接塞进原 R/C 元件值而不做映射。",
      ["local-plecs"]),
entry("buck-identification-formulas", "L/C/R 积分辨识回归 / Integral identification",
      "辨识 识别 积分 回归 最小二乘 lcr parameter identification integral regression least squares",
      "本条仅适用于未开启寄生电阻的理想模型（或 rL=rC=0）。已知 Vin、理想非同步 Buck、区间内 Rload 恒定。实测 PWM 模式忽略反馈取电，支持 L/C/R 联合辨识或固定 R 的 L/C 辨识；已确认配置的控制器重建模式计入 isense，仅支持固定已知 R 的 L/C 辨识。下列先给基础积分式，再给当前抗噪加权积分式。",
      """对窗口 [ta,tb]：L ΔiL=∫(q Vin-vo)dt，记 yL=∫(q Vin-vo)dt。
最小二乘：min_{L>0} Σw[yL,w-L ΔiL,w]^2。
电容 KCL 积分：∫iL dt=C Δvo+G∫vo dt，G=1/Rload。
Xw=[Δvo,w, ∫vo dt]；θ=[C,G]^T；min_{C>0,G>0} ||Xθ-y||²，Rload=1/G。
固定 R 时：C Δvo=∫iL dt-(1/R)∫vo dt。
完整反馈修正：把回归右侧 ∫iL dt 改为 ∫(iL-isense)dt。
变量负载：∫iL dt=C Δvo+∫Gload(t)vo dt+∫isense dt，不能直接当作单一常数 G 回归。
端点零权重：u=(t-ta)/(tb-ta)，φ=u²(1-u)²，φ(ta)=φ(tb)=0，φ'=dφ/dt。
加权电感式：L[-∫φ' iL dt]=∫φ(q Vin-vo)dt。
加权电容式：C[-∫φ' vo dt]+G∫φ vo dt=∫φ(iL-isense)dt。
实测 PWM 模式取 isense=0；控制器重建模式使用训练段重建的 isense，G=1/R 已知。""",
      "含关断零电流段的窗口不满足电感积分方程，要从电感回归中排除。C/G 两列需线性独立且有动态激励；仅稳态 DC 无法识别 C。当前 weighted_integral 使用训练段 2/5/10 周期窗口和带正值边界、参数缩放的回归，直接输出加权积分参数；pann 使用同一估计初始化，再以波形损失微调，不保证更准确。两种方法在控制器重建模式均已计入取样支路。旧 integral API 保留基础积分算法供复现，仅支持实测 PWM；不能把旧结果当作加权积分结果。",
      ["local-fitter", "local-plecs"]),
entry("buck-identifiability", "可辨识性、噪声与参数误差 / Identifiability",
      "可辨识 条件数 噪声 误差 原因 修改 计划 rank noise identifiability bias error",
      "区分数据不足、模型遗漏和算法误差；不把波形拟合成功当作参数唯一或准确的证明。",
      """联合 C/G 需要 rank(X)=2；归一化列后的 κ2(X)=σmax/σmin 衡量相关性。
简化窗口方程：L=yL/ΔiL，C=(∫iL dt-G∫vo dt)/Δvo，仅在分母不接近零时有意义。
遗漏 isense 时，稳态 Gfit≈Gload+Isense/Vo，因而 Rfit 可能略小于真实负载。
若有独立真值 θtrue：relative_error=|θhat-θtrue|/|θtrue|×100%。
PWM 时移 δt 导致开关电压积分误差量级约 Vin·δt（单边沿）。""",
      "先查单位、PWM 对齐、Vin、负载分段，再查初值、取电支路、ESR/绕组压降和采样。积分可减少数值微分放大，但电压/电流同时带噪声时普通最小二乘仍会有自变量噪声偏差；必要时做多工况、工具变量或总最小二乘验证。",
      ["local-fitter", "local-plecs"]),
entry("buck-validation", "波形统计、验证与误差指标 / Validation metrics",
      "rmse nrmse 验证 时间加权 统计 平均 误差 validation metrics waveform mean",
      "非均匀时间戳、连续时间统计。波形统计和误差采用梯形积分；旧 integral 的测量积分也采用梯形规则。当前加权积分对分段线性测量与权函数采用三点 Gauss 求积，PWM 保持零阶保持。",
      """T=tend-tstart；mean(x)=(1/T)∫x(t)dt；RMS(x)=sqrt[(1/T)∫x(t)^2dt]。
RMSE=sqrt[(1/T)∫(xhat-x)^2dt]；NRMSE%=100 RMSE/max(RMS(x),10^-9)。
梯形规则：∫x dt≈Σ(x[k]+x[k+1])/2·(t[k+1]-t[k])。
PWM 零阶保持：∫q Vin dt≈Σ q[k] Vin·(t[k+1]-t[k])。
训练分界 t_split=t_start+f_train(t_end-t_start)。
连续验证：只在所选区间起点初始化，预测贯穿训练和后段，验证段不重置为测量状态。""",
      "RMS/NRMSE 归一化定义需说明，不要与按峰峰值归一化混用。实测 PWM 模式以同一记录的实测 PWM 连续前向预测，不是自主闭环；已知控制器重建模式在训练段重建 PWM 和取样支路，验证时以预测电压驱动已知控制器，自主闭环运行，不使用留出电压或实测 PWM 驱动。两种模式均按时间划分同一记录的训练段和留出段，不在留出段重置状态，也都不是独立工况验证。加权积分从首个测量状态的非负投影开始；简化 PANN 联合初值模式仅采用首窗口同轮次估计初值，固定测量初值模式作为对照；控制器状态使用已确认的初态。波形误差比较也受初态策略影响。没有独立参数真值就不报告参数真实误差，低波形误差或训练稳定不能证明参数准确。",
      ["local-fitter"]),
]


FORMULA_DOCUMENTS.extend([
entry("buck-parasitics-model", "已知绕组电阻与电容 ESR：非理想 Buck 状态模型",
      "寄生 内阻 串联 电阻 ESR rL rC 非理想 输出端 电容内部 parasitic resistance terminal voltage",
      "include_parasitics=true；LC/LCR模式rL、rC为用户提供的非负已知常数。LC_RL_RC模式自动开启寄生电阻并固定负载R，前端每项正数固定、空白估计、0忽略。旧接口未启用 joint_zero_is_fixed 时按旧语义重放。不开启时两者按0计算。电路为L串rL、C串rC；R为负载。无ESL、漏电、器件压降或故障支路。",
      """G=1/R；iC=iL-G vo-isense；vo=vC+rC iC。
vC=(1+rC G)vo-rC(iL-isense)。
导通/续流：L diL/dt=q Vin-vo-rL iL；C dvC/dt=iL-G vo-isense。
实测PWM：isense=0；vo=(vC+rC iL)/(1+rC G)。
控制器重建：isense=a vo+b(x2,x3)，vo=[vC+rC(iL-b)]/[1+rC(G+a)]；a、b由既有RC控制网络求得。
关断且iL=0：保持iL=0，C dvC/dt=-G vo-isense；不强行使用L di/dt=-vo。
实测PWM的零电流段：vC(t)=vC(t0)exp[-(t-t0)/((R+rC)C)]。
rL=rC=0时vC=vo，精确退化为理想模型。""",
      "CSV映射电压为输出端vo，不是理想电容内部vC。连续验证以内部vC积分，再转换为vo比较；控制器也由vo驱动。两种PWM路径分别保持原有取样支路处理。LC/LCR开启后rL/rC缺失即拒绝计算，可明确填0。LC_RL_RC 网页输入留空才估计，显式 0 表示忽略该电阻。正常寄生电阻不代表损坏。",
      ["local-fitter", "local-controller"]),
entry("buck-parasitics-integral", "含已知寄生电阻的积分与抗噪加权积分辨识",
      "积分 抗噪 加权 回归 内阻 ESR rL rC C R 非线性 bilinear integral regression",
      "与buck-parasitics-model相同；LC/LCR下rL/rC固定已知，LCR仅实测PWM支持；LC_RL_RC固定R并逐项固定或估计寄生电阻，支持实测与控制器重建。仅使用训练段。",
      """端点差分算子D(f)=f(tb)-f(ta)，积分算子I(f)=∫f dt。
抗噪加权时替换为D(f)=-∫φ' f dt、I(f)=∫φ f dt；φ=u²(1-u)²，端点φ=0。
电感：L D(iL)=I(q Vin-vo-rL iL)。排除含关断零电流的电感窗口。
电容：z=D(vo)-rC D(iL)+rC D(isense)；V=I(vo)；J=I(iL-isense)。
C[z+rC G D(vo)]+G V=J。
LC：G已知，使用列z+rC G D(vo)，目标J-G V，对C做带正值边界最小二乘。
LCR：最小化Σ{C[z+rC G D(vo)]+G V-J}²；保留C G交叉项，不能沿用理想两列线性回归。
LCR雅可比列：z+rC G D(vo)，C rC D(vo)+V；缩放并检查列相关性。
固定rC=0退化到原积分公式；固定rL=0时电感积分式也恢复原式。
LC_RL_RC：L D(iL)+rL I(iL)=I(q Vin-vo)，未知rL时联合回归L、rL；固定rL时移到右侧。
iC=iL-vo/R-isense，C D(vo)-B D(iC)=I(iC)，B=C rC。
未知rC先线性估计C、B，再约束最小二乘细化C>0、0<=rC<=1000，保留C*rC乘积；固定rC时仅回归C。
电感、电容分别做缩放列条件数检查，并报告两者最大值；加权形式使用同样D、I替换。""",
      "原始integral采用端点差分，加权积分采用分部积分避免直接求导；两者均支持已知寄生电阻。简化 PANN 使用对应加权积分作为初值。在简化模型中，选择 LC_RL_RC 才会估计留空的 rL/rC。弱动态、噪声或C/G相关仍可导致辨识不可靠。",
      ["local-fitter", "local-parasitics"]),
entry("buck-parasitics-pann", "含已知寄生电阻的 PANN 递推与验证",
      "PANN 物理网络 欧拉 ESR rL rC 内阻 初值 电压 递推 parasitic recurrent Euler",
      "LC/LCR下rL/rC固定输入；LC_RL_RC固定负载R、始终训练L/C，电阻正数固定、显式 0 忽略，仅训练留空的 rL/rC。窗口状态以[iL,vo]表示，训练损失比较输出端vo。",
      """每步由状态恢复vC,k=(1+rC/R)vo,k-rC(iL,k-isense,k)。
iL,k+1=max(0,iL,k+Δt/L·[va,k-vo,k-rL iL,k])。
关断且iL,k<=0时va,k=vo,k；其他情况va,k=qk Vin。
vC,k+1=vC,k+Δt/C·[iL,k-vo,k/R-isense,k]。
vo,k+1=[vC,k+1+rC(iL,k+1-isense,k+1)]/(1+rC/R)。
实测PWM取isense=0；重建训练提供当前步和下一步的取样电流，均来自训练段。
损失为iL、vo通道按训练尺度归一化后的波形均方误差；LC/LCR下rL/rC没有梯度优化；LC_RL_RC下对未知电阻使用正值参数化并参与梯度，已知正数不更新。
初始化按固定/未知掩码回归；训练输出五元组[L,C,R,rL,rC]，连续留出验证使用该轮实际电阻，不能使用未知输入占位0；参数与初始状态取同一最佳训练轮次。""",
      "初值联合估计仍仅使用训练段。留出段不重置到观测：实测PWM连续积分；重建PWM由预测vo驱动RC控制器，联立取电与ESR代数关系。默认关闭与LC/LCR显式零电阻保留理想算法；联合模式的0表示未知，训练正值下限为1e-9Ω，触及边界应复核。高损耗或极小L/C可能导致Euler数值不稳定，需检查步长与模型，不能将发散解释成器件损坏。",
      ["local-pann-parasitics", "local-fitter", "local-controller"]),
])
