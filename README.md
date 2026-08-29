# 实验4：Zemax–自研 RCWA 独立交叉验证

本实验目标是使用 Ansys Zemax OpticStudio 的 RCWA 衍射 DLL，与工程内 MATLAB RCWA 对双分区反射式铝闪耀光栅进行独立数值交叉验证。

## 如何使用

1. 将整个目录设为 Agent 的工作目录。
2. 把 `AGENT_PROMPT.md` 全文作为任务提示词发送给 Agent。
3. Agent 应先运行：

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\check_environment.ps1
   python .\scripts\validate_project.py
   ```

4. Agent 完成实现后，应提供一条端到端复现命令，并通过：

   ```powershell
   python .\scripts\validate_project.py --final
   ```

## 当前随包提供

- 完整 Agent 执行提示词和验收标准；
- 固定物理口径、实验案例和数值配置；
- Rakić–Brendel–Bormann 铝材料数据快照；
- 当前论文工作流使用的 MATLAB RCWA 引擎快照；
- Zemax/ZOS-API 环境检查脚本；
- 工程结构和结果 schema 检查脚本；
- GitHub 提交边界和结果目录约定。

## 科学结论边界

该实验属于独立商业求解器交叉验证，不是实物光学测量。Zemax 两分区按面积追迹与数值加权一致，只能验证局部周期近似下的系统级能量合成，不能证明分区交界处不存在严格电磁耦合。


## 主要入口

- Agent任务：`AGENT_PROMPT.md`
- 实验方法：`docs/methodology.md`
- 验收标准：`docs/acceptance_criteria.md`
- 字段规范：`docs/result_schema.md`
- 总配置：`configs/experiment_config.yaml`
- 案例表：`configs/validation_cases.csv`

## 当前运行状态

本轮真实运行已完成 MATLAB 与 Zemax 的 12/12 启用案例在 `M=10,N=25,termination=1.0 µm` 基线下的全谱覆盖；双区案例均保留两个独立分区及面积加权结果。Zemax 基线通过可恢复的 5 波长分块执行，最终请求使用严格 `SourceRay`、TE Jones 向量、偏振和 `SplitNSCRays`，并保留 ZRD 分段证据。

20 个可比较条目中有 13 个达到预注册交叉验证阈值，7 个真实条目未达到；因此这不是“全案例全通过”的科学结论。预注册 `M=25,N=100` 生产档已做真实点检和收敛记录，但完整 Zemax 生产光谱尚未完成，详情见 `reports/final_report.md`、`logs/failure_registry.csv` 和 `experiment_manifest.json`。工程结构校验通过 `python scripts/validate_project.py --final`，但该校验不等价于所有科学阈值通过。
