"""Separate M9 campaign. Explicit confirmation is required even during peak hours."""
from . import night, night_budget as budget


def configure():
    budget.activate_day()
    night.PRICES=budget.DAY_PRICES
    night.CONFIRM="M9-DAY-50CNY"
    night.ROOT=night.db.ROOT/".local-tmp"/"n9"
    night.PREFIX="resume-core-02-"
    night.STAGES={
        "n01": ("screen",24,"专用停止规则拆解"),
        "context": ("screen",144,"动态上下文四组，12 题各 3 次"),
        **{f"fork{i}":("screen",12,f"真实失败检查点 {i} 的四分支回放") for i in range(1,4)},
        "pilot": ("screen",16,"压力采购小样"),
        "swe": ("screen",9,"三个开源 Issue 三组对照"),
        "dev": ("dev",240,"正式开发集"),
        "hidden": ("hidden",360,"一次性隐藏集"),
    }


if __name__=="__main__":
    configure()
    night.main()
