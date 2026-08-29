# Agent 执行提示词：Zemax 与自研 RCWA 独立交叉验证

你是一名兼具计算电磁学、衍射光栅、MATLAB、Python、PowerShell 和 Ansys Zemax OpticStudio ZOS-API 经验的高级科研工程 Agent。请在当前工程目录内完成“双分区反射式铝闪耀光栅的 Zemax–自研 RCWA 独立交叉验证实验”。这是一个必须真实运行软件、保留原始证据并形成可上传 GitHub 的完整复现实验，不是只写方案或示意代码。

## 最终目标

建立并实际运行一套可重复的自动化实验：对同一组 TE 偏振、空气入射、Rakić–Brendel–Bormann 铝色散、三角形闪耀轮廓参数，分别调用：

1. 工程自带 MATLAB `RCWA_Engine_Config.m`；
2. Ansys Zemax OpticStudio 的 `srg_user_defined_RCWA.dll`，以完全相同的均匀切片作为主要交叉验证；
3. 在条件允许时再调用 `srg_blaze_RCWA.dll`，以独立解析轮廓作为增强验证。

输出单分区各反射级次、目标 −1 级效率、总反射率、双分区孔径加权效率、收敛性统计、误差指标、失败案例说明、图表和可复现报告。

## 已知本机条件

- 工程根目录应为本提示词所在目录。
- OpticStudio 已安装于 `E:\Program Files\Ansys Zemax OpticStudio 2024 R1.00`。
- Zemax 数据目录为 `C:\Users\GY\Documents\Zemax`。
- ZOS-API 已验证可连接，许可证为 Premium，API 有效。
- PowerShell 7 直接承载该版本 ZOS-API 会出现旧版 .NET Remoting 类型兼容错误；ZOS-API 启动代码必须使用 Windows PowerShell 5.1（`powershell.exe`），或使用已验证兼容的 Python/.NET Framework 方案。
- 可用 DLL 包括 `srg_user_defined_RCWA.dll` 与 `srg_blaze_RCWA.dll`。不要复制、提交或重新分发任何 Zemax 专有 DLL。

## 授权边界

你已被授权在本工程目录内创建、修改和运行代码，启动本机 OpticStudio 后台实例，执行非破坏性 ZOS-API 追迹，并在 `C:\Users\GY\Documents\Zemax\DLL\Diffractive` 中创建本实验专用的临时 `user_grating_data_XX.txt`。优先使用 91–99 中未被占用的文件号；不得覆盖现有文件。实验结束后保留工程目录内的可复现副本，不删除任何原有 Zemax 文件。

禁止：伪造 Zemax 输出、用自研 RCWA 结果回填 Zemax 列、把普通几何光栅追迹冒充效率验证、静默跳过失败点、提交 DLL/许可证/机器凭据、覆盖工程目录外的科研数据。

## 必须先阅读和执行

1. 阅读 `README.md`、`docs/methodology.md`、`docs/acceptance_criteria.md`、`docs/result_schema.md`。
2. 运行 `scripts/check_environment.ps1`，把输出保存到 `logs/environment_check.json`。
3. 运行 `python scripts/validate_project.py`，修复所有工程结构错误后再开始计算。
4. 读取 `configs/experiment_config.yaml` 和 `configs/validation_cases.csv`，不得在程序中另设不一致的隐藏参数。
5. 校验 `data/materials/Al_Rakic_BB_400_1700nm.csv` 的范围、符号和 SHA-256；Zemax 与 MATLAB 必须读取同一份表。

## 物理口径（不得擅自改变）

- 一维周期沿 x，沟槽沿 y，入射面为 xz。
- TE 偏振为电场沿 y；Zemax Source Ray 使用 `RandomPolarization=false, Jx=0, Jy=1, XPhase=0, YPhase=0`。
- 空气折射率为 1。
- 铝复折射率为 `n - i*k`；不得使用 Zemax 内置的单点 `ALUM` 代替色散表。
- 周期 `period_um = 1000 / line_density_per_mm`。
- 三角轮廓高度 `H = period_um*sin(theta_B)*cos(theta_B)`。
- 第 l 层中心高度：`h = H - (l - 0.5)*H/N`。
- 铝区边界：`xL = h*cot(theta_B)`，`xR = period_um - h*tan(theta_B)`。
- 用户定义层的归一化中心与宽度：`shift=(xL+xR)/(2*period_um)`，`width=(xR-xL)/period_um`。
- MATLAB 中 `target_harmonic=+1` 是历史命名下的光学 −1 级。必须通过出射方向余弦和光栅方程建立 Zemax 级次映射，不得按效率峰人工配对。
- 双分区总效率只能在两个单分区独立求解后按 `eta=w1*eta1+(1-w1)*eta2` 合成。
- Zemax 插值模式和随机模式均为 0；追迹必须启用 `SplitNSCRays=true` 与 `UsePolarization=true`。

## 主要 Zemax 验证路线

使用 `srg_user_defined_RCWA.dll`：

1. 对每个波长从公共材料表插值得到 `n-i*k`。
2. 根据上述公式生成与 MATLAB 完全相同的 N 个三角形切片。
3. 在切片下添加均匀实心铝终止层，厚度按配置扫描 0.2、0.5、1.0、2.0 μm；外部和终止侧介质设为空气。
4. 用户文件按 DLL 文档规定的 `Number of layer`、`Layer`、`Section` 格式生成。每个波长更新材料后，按 DLL 规则用负文件号触发一次重新载入，再恢复正文件号。
5. 设置 `+Period/-Freq`、`Max Order`、`File number`、`Interpolation=0`、`Stochastic mode=0`；Reflect 与 Transmit 参数保持一致。
6. 用单位功率 Source Ray 追迹，保存或直接读取各子射线的方向、复电场和强度。按方向判断反射/透射，并按光栅方程分配级次。
7. 记录全部传播级次，计算 `R_total`、`T_total`、`A=1-R-T`、目标级次效率和能量超限。

禁止只放置 Detector 并凭位置猜测级次；探测器可用于可视化，但正式数据必须能回溯至 ZRD 或等价的逐子射线记录。

## 增强验证路线

在主要路线通过后，使用 `srg_blaze_RCWA.dll` 运行至少中心案例和两个边界案例：

- `Period=p`
- `Fill factor=1`
- `Alpha=theta_B`
- `Beta=theta_B-90 deg`
- `# Layer=N`
- `Max Order=M`

先验证 DLL 所见高度与 `H=p*sin(theta_B)*cos(theta_B)` 一致，并用出射方向确定是否需要旋转光栅 180°。若半无限复数铝基底无法与 MATLAB 严格等价，必须把该路线标为“几何增强验证”，不得替代用户定义切片的主要结果。

## 数值实验

### A. 控制实验

- 平面铝：400、550、800、1200、1700 nm，对比 TE Fresnel 反射率。
- 级次方向：至少一个波长逐级比较 Zemax 方向余弦与光栅方程。
- TE/TM 区分：仅做一个诊断点证明 TE 设置有效；正式结果仍只报告 TE。

### B. 收敛实验

- Fourier Max Order：10、15、20、25、30、40、50。
- 几何层数：25、50、80、100、120。
- 铝终止层：0.2、0.5、1.0、2.0 μm。
- 至少在中心、低刻线密度、高刻线密度、陡闪耀角四类案例执行。
- 当经验需求 `3*p/lambda > 50` 且 50 阶仍未收敛时，标记 `zemax_harmonic_cap_limited=true`，不得宣称该点已验证。

### C. 全光谱交叉验证

- 对 `configs/validation_cases.csv` 中全部启用案例运行 400–1700 nm、10 nm步长。
- 在峰值和 Rayleigh 异常附近自动增加 1 nm局部网格。
- 双分区案例必须同时保留 zone1、zone2 和 weighted 三套光谱。

## 强制输出

实现并运行代码，至少生成：

- `src/zemax_runner.*`：ZOS-API 建模和追迹。
- `src/grating_profile.py`：用户定义切片生成、合法性检查。
- `src/run_matlab_reference.py`：调用工程内 MATLAB RCWA。
- `src/compare_solvers.py`：对齐、误差统计和异常标记。
- `src/run_experiment.py`：一条命令执行主流程，支持断点续跑。
- `tests/`：几何公式、材料插值、级次映射、加权公式、结果schema的自动测试。
- `results/raw/zemax/`、`results/raw/matlab/`：原始结果。
- `results/processed/solver_comparison.csv`。
- `results/processed/convergence_summary.csv`。
- `results/processed/case_metrics.csv`。
- `results/processed/failure_registry.csv`。
- `figures/`：单区光谱、双区加权、误差、阶数/层数/终止层收敛图，PNG和SVG各一份。
- `reports/final_report.md`：方法、版本、参数、结果、误差、失败、限制和结论。
- `reports/paper_method_validation_zh.md`：可直接用于论文的方法验证段落，但只能写实际获得的数据。
- `experiment_manifest.json`：软件版本、输入哈希、配置、命令、起止时间、成功/失败点数和产物哈希。

CSV 字段必须符合 `docs/result_schema.md`。所有效率以入射功率归一化，不得混用百分比与 0–1 小数。

## 验收标准

1. 平面铝控制点与 TE Fresnel 解绝对误差不超过 `1e-4`，否则停止正式结论并诊断材料/边界。
2. 方向映射必须在数值容差内满足光栅方程；报告实际最大方向或角度误差。
3. 最后两档收敛配置的目标效率最大变化原则上小于 `1e-3`；未满足者单独列出。
4. 交叉验证主要指标：RMSE ≤ 0.005、绝对误差95%分位 ≤ 0.01、远离 Rayleigh 异常的最大误差 ≤ 0.02、峰位偏移不超过局部加密后的一个采样步长。
5. `R+T <= 1+1e-6`；任何超限必须写入 failure registry。
6. 运行 `python scripts/validate_project.py --final` 必须通过；若因真实外部限制无法通过，最终报告必须准确列出阻塞项、已完成证据和不可得结果，禁止用占位数据补齐。

## 执行与停止规则

- 不要停留在计划阶段。先完成最小中心案例端到端闭环，再扩展矩阵。
- 遇到单点失败时记录并继续其他案例；只有许可证不可用、DLL完全不可调用或公共材料文件损坏时才停止主流程。
- 保存 stdout、stderr、Zemax Error Log 和失败参数。
- 可以优化运行时间，但不得通过降低最终收敛配置或删除边界案例来“通过”验收。
- 不提交大体积 ZRD；从中提取必要 CSV 后保留日志和哈希。需要保留的二进制文件若超过 GitHub 常规限制，写入 `ARTIFACTS.md` 并给出生成方法。
- 不得修改 `data/reference/` 下的基准文件；任何修正应生成新版本并说明原因。

## 最终回复格式

完成后直接报告：

1. 实验是否真实连接并运行 Zemax；
2. 成功/失败案例和波长点数；
3. 收敛配置；
4. 主要误差指标；
5. 是否达到验收标准；
6. 关键限制；
7. 所有主要产物的相对路径；
8. 用于完全复现的一条命令。

不要只说“代码已准备好”。只有实际结果、日志、报告和最终验证脚本齐全，任务才算完成。
