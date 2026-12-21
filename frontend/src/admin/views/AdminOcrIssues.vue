<template>
  <div class="wrap">
    <div class="panel-head">
      <h2>OCR 异常管理</h2>
      <p class="sub">
        目录监控识别后无法自动入库的图片（充电订单 / APP 月报 / 加油机照片）。
        核对原图 → 修正字段 → 确认入库，或忽略。处理完即从此列表消失。
      </p>
    </div>

    <!-- 统计 -->
    <div class="stat-row">
      <div class="stat err">
        <span class="k">待处理</span>
        <span class="v">{{ stats.pending ?? 0 }}</span>
      </div>
      <div class="stat warn">
        <span class="k">疑似重复</span>
        <span class="v">{{ stats.duplicate ?? 0 }}</span>
      </div>
      <div class="stat">
        <span class="k">本周已处理</span>
        <span class="v">{{ stats.done_this_week ?? 0 }}</span>
      </div>
    </div>

    <div v-if="isMobile" class="admin-mobile mobile-shell">
      <div class="m-filter admin-m-filter">
        <div class="m-frow">
          <select v-model="filters.status" class="m-inp" aria-label="处理状态" @change="onStatusChange">
            <option value="pending">待处理</option>
            <option value="ignored">已忽略</option>
            <option value="all">全部</option>
          </select>
          <select v-model="filters.category" class="m-inp" aria-label="异常原因">
            <option value="">全部原因</option>
            <option v-for="c in categoryOptions" :key="c.value" :value="c.value">{{ c.label }}</option>
          </select>
        </div>
        <div class="m-frow">
          <input
            v-model="filters.keyword"
            class="m-inp"
            type="search"
            placeholder="搜索文件名 / 异常原因"
            aria-label="搜索异常"
            @keyup.enter="reload"
          />
          <button class="m-btn pri" type="button" @click="reload">查询</button>
          <button class="m-btn" type="button" @click="doReset">重置</button>
        </div>
        <div class="m-count">
          <span>当前 <b>{{ total }}</b> 条</span>
        </div>
      </div>

      <MobilePager :page="page" :pages="mobilePages" @change="onMobilePage" />

      <p v-if="loading" class="admin-m-empty">加载中…</p>
      <p v-else-if="!rows.length" class="admin-m-empty">当前筛选条件下没有 OCR 异常</p>
      <template v-else>
        <div v-for="row in rows" :key="row.notification_id" class="m-rec admin-m-card">
          <div class="m-rec-h">
            <div>
              <div class="m-rec-date">{{ typeLabel(row.image_type) }} · #{{ row.notification_id }}</div>
              <div class="m-rec-id">{{ dateTime(row.created_at) }}</div>
            </div>
            <span class="admin-m-tag" :class="row.status === 'ignored' ? 'muted' : 'warning'">
              {{ row.status === "ignored" ? "已忽略" : causeLabel(row.category) }}
            </span>
          </div>
          <p class="admin-m-msg">{{ detailSummary(row) }}</p>
          <div v-if="row.file_name || row.has_image" class="admin-m-meta">
            <span v-if="row.file_name">文件 <b>{{ row.file_name }}</b></span>
            <span v-if="row.has_image">有原图</span>
          </div>
          <div class="admin-m-actions">
            <template v-if="row.status === 'ignored'">
              <button class="m-btn" type="button" @click="restoreRow(row)">恢复</button>
              <button class="m-btn danger" type="button" @click="deleteRow(row)">删除</button>
            </template>
            <template v-else>
              <button class="m-btn primary" type="button" @click="openReview(row)">处理</button>
              <button v-if="row.has_image" class="m-btn" type="button" @click="openImage(row)">原图</button>
              <button class="m-btn" type="button" @click="ignoreRow(row)">忽略</button>
              <button class="m-btn danger" type="button" @click="deleteRow(row)">删除</button>
            </template>
          </div>
        </div>
      </template>
      <p class="admin-m-note">「处理」会打开核对弹窗：原图、可编辑字段与已有订单对照已按手机竖排。</p>
    </div>

    <template v-else>
    <!--
      筛选 + 分页工具条（2026-11-17 修）：
        原来 TablePager 放在表格**下面**，而且写成了 v-model:size
        （组件实际 prop 是 pageSize → v-model:page-size），
        导致分页控件传到空值、页面下方还多出一条挤成两行的分页条。
      现在按其它 7 个表格页的写法：TablePager 放表格上方，
      筛选控件进 #left 插槽，条数统计进 #right 插槽。
    -->
    <TablePager
      v-model:page="page"
      v-model:page-size="pageSize"
      :total="total"
      :show-font-control="false"
      @change="load"
      @size-change="onSizeChange"
    >
      <template #left>
        <!--
          状态筛选（用户 2026-11-18 新增）
          ---------------------------------
          用户：「把 OCR 异常管理 通知ID8 点了忽略 然后再也找不到了。」
          根因：列表原来写死 status=pending，忽略后这条在**任何界面**都不再出现。
          现在可以切到「已忽略」把误点的那条找回来，并在行内直接「恢复」。

          ⚠ 必须绑 @change="onStatusChange"：
            第一版漏了它，切换下拉后列表纹丝不动，用户以为没实现
            （2026-11-18 用户复测：「选中这 3 个，下面的通知没有任何变化」）。
            其它筛选（原因/关键字）是配合「查询」按钮用的，
            但状态下拉是"视图切换"，应该立刻生效。
        -->
        <el-select
          v-model="filters.status"
          size="small"
          style="width:120px"
          @change="onStatusChange"
        >
          <el-option label="待处理" value="pending" />
          <el-option label="已忽略" value="ignored" />
          <el-option label="全部" value="all" />
        </el-select>
        <el-select v-model="filters.category" placeholder="全部原因" size="small" style="width:160px" clearable>
          <el-option label="全部原因" value="" />
          <el-option v-for="c in categoryOptions" :key="c.value" :label="c.label" :value="c.value" />
        </el-select>
        <el-input
          v-model="filters.keyword"
          placeholder="搜索文件名 / 异常原因"
          size="small"
          style="width:220px"
          clearable
          @keyup.enter="reload"
        />
        <el-button size="small" type="primary" @click="reload">查询</el-button>
        <el-button size="small" @click="doReset">重置</el-button>
        <!-- 用户 2026-11-15：上传测试识别已迁移到「识别特征管理」页，
             这里不再重复提供（那个页面本来就是调规则的地方，更合适）。 -->
      </template>
      <template #right>
        <span class="count">当前 {{ total }} 条</span>
      </template>
    </TablePager>

    <!-- 列表 -->
    <div class="table-scroll">
      <el-table
        v-loading="loading"
        :data="rows"
        size="small"
        border
        stripe
        row-key="notification_id"
      >
        <!--
          列宽口径（用户 2026-11-18 二次修正）
          ------------------------------------
          · ID 固定 70（记忆 M-55）
          · 识别时间 / 类型 / 异常原因 **按内容算真实宽度**（computeColumnWidths）
          · 通知详情**填充剩余**（不设 width，让它吃掉余量）
          · 操作列按 4 个按钮 + 一字间距算

          ⚠ 第一版用了 `min-width` 想让这三列"自适应"，结果是错的：
            el-table 的 min-width 只是**下限**，剩余空间会在所有 min-width 列之间
            **均分**，于是每列都被拉宽、留出大片空白（用户截图指出）。
            正确做法和其他列表页一致：用 computeColumnWidths 按内容算出像素值
            写进 `width`，剩下来的自然全归「通知详情」。
        -->
        <el-table-column prop="notification_id" label="ID" width="70" align="left" fixed />
        <!-- 识别时间紧跟 ID（用户 2026-11-17 要求从末尾移到第 2 列）
             2026-11-18：点击可打开「通知详情」弹窗（样式参考通知与异常页） -->
        <el-table-column label="识别时间" :width="autoWidths.__time" align="left">
          <template #default="{ row }">
            <span class="time-link" title="点击查看通知详情" @click.stop="openDetail(row)">
              {{ dateTime(row.created_at) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="类型" :width="autoWidths.__type">
          <template #default="{ row }">
            <span class="tag" :class="typeClass(row.image_type)">
              {{ typeLabel(row.image_type) }}
            </span>
          </template>
        </el-table-column>
        <!--
          异常原因（用户 2026-11-18 二次调整）
          ----------------------------------
          只保留**类别标签**（如「同月已存在」「疑似重复」）。
          后面的补充说明（「2026-06」、与哪条重复）挪到「通知详情」列，
          与通知详情合并显示 —— 用户要求：
              「把一次原因列改为只显示原因，后面的说明改为在通知详情显示，
                与原来的内容合并。」
        -->
        <el-table-column label="异常原因" :width="autoWidths.__cause">
          <template #default="{ row }">
            <span class="pill" :class="causeClass(row)">{{ causeLabel(row.category) }}</span>
          </template>
        </el-table-column>

        <!--
          通知详情（用户 2026-11-18）
          --------------------------
          原来是「文件名」列。用户要求改成「通知详情」，承载：
            · 通知标题（title）
            · 原来跟在异常原因后面的补充说明（月份 / 与哪条重复）
            · 文件名
          悬停看全文，内容多的用省略号。
        -->
        <el-table-column label="通知详情" min-width="380">
          <template #default="{ row }">
            <div class="detail-cell" :title="detailText(row)">
              <span class="detail-title">{{ detailSummary(row) }}</span>
              <span v-if="row.duplicate_records && row.duplicate_records.length" class="dup-list">
                <span class="dup-label">与</span>
                <a
                  v-for="d in row.duplicate_records"
                  :key="d.record_id"
                  href="javascript:void(0)"
                  class="dup-link"
                  :title="dupTitle(d)"
                  @click.stop="goToRecord(d)"
                >充电记录 #{{ d.record_id }}</a>
                <span class="dup-label">重复</span>
              </span>
              <span v-if="row.has_image" class="detail-file">{{ row.file_name || "—" }}</span>
              <span v-else class="no-file">无关联图片（来自识别规则建议）</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" :width="actionWidth" fixed="right">
          <template #default="{ row }">
            <div class="cell-actions">
              <!--
                操作列按**行自己的状态**决定（不是按当前视图）。

                用户 2026-11-18 截图发现的问题：在「全部」视图里，
                已忽略的 #8 显示的仍是「处理 / 原图 / 忽略 / 删除」，
                点「处理」或「忽略」对一个已忽略的记录没有意义。
                所以判断条件改成 `row.status === 'ignored'`，
                这样不管在「已忽略」还是「全部」视图，行为都正确。
              -->
              <template v-if="row.status === 'ignored'">
                <el-button link type="success" size="small" @click="restoreRow(row)">
                  恢复
                </el-button>
                <!-- 用户 2026-11-22：删除文案统一为「删除」，是否连图片一起删在确认框里勾选 -->
                <el-button
                  link
                  type="danger"
                  size="small"
                  @click="deleteRow(row)"
                >删除</el-button>
              </template>
              <template v-else>
                <el-button link type="primary" size="small" @click="openReview(row)">处理</el-button>
                <el-button
                  v-if="row.has_image"
                  link
                  type="primary"
                  size="small"
                  @click="openImage(row)"
                >原图</el-button>
                <el-button link type="warning" size="small" @click="ignoreRow(row)">忽略</el-button>
                <!-- 用户 2026-11-22：删除文案统一为「删除」 -->
                <el-button
                  link
                  type="danger"
                  size="small"
                  @click="deleteRow(row)"
                >删除</el-button>
              </template>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>
    </template>

    <!-- ==================== 处理弹窗（用户 2026-11-18 三栏重构） ====================
         布局：
            ① 报错原因（保留，横跨整宽）
            ② 三栏横向：左图 | 中「异常订单」（可编辑） | 右「充电订单 #ID」（只读）
         删除：原来的「识别到的文字」整块 box（用户明确要求删）
    -->
    <el-dialog
      v-model="reviewVisible"
      :title="reviewTitle"
      width="1320px"
      align-center
      :close-on-click-modal="false"
      class="review-dialog"
    >
      <div v-loading="detailLoading">
        <!-- ① 报错原因（保留） -->
        <div class="box">
          <div class="box-h">报错原因</div>
          <div class="box-b">
            <div class="errbox">
              <div class="et">⚠ {{ issue.notification?.title || "" }}</div>
              <div class="msg">{{ issue.notification?.message || "" }}</div>
            </div>
          </div>
        </div>

        <!-- ② 三栏：图片 | 异常订单（可编辑） | 原始充电订单（只读） -->
        <div class="split3">
          <!-- ===== 左侧：图片 ===== -->
          <div class="col-img3">
            <div class="box img-box">
              <div class="box-h img-title">
                原始图片（<span class="fname">{{ issue.image?.file_name || "—" }}</span>）
              </div>
              <div class="box-b img-area">
                <!--
                  图片加载失败要明确提示（用户 2026-11-18）：
                    原图接口在文件不存在时返回 404，之前只显示浏览器的破图占位符，
                    用户完全不知道是"文件没了"还是"页面没加载好"。
                    典型场景：图片被改名 / 挪走 / 删除后，遗留的 OCR 异常通知
                    仍然指向旧路径 —— 这时必须告诉他"找不到原文件"，
                    并说明该记录指向的文件名，方便他核对。
                -->
                <div
                  v-if="issue.notification_id && !failedImages[issue.notification_id]"
                  class="imgwrap"
                  @click="openPreviewFromDialog"
                >
                  <img
                    v-if="imageSrc"
                    :src="imageSrc"
                    alt="原图"
                    @error="onImageError(issue.notification_id)"
                  />
                  <span class="zoom-hint">点击放大</span>
                </div>
                <div v-else-if="issue.notification_id" class="no-img no-img-failed">
                  <div>
                    <div class="no-img-title">⚠ 找不到原图文件</div>
                    <div class="no-img-hint">
                      记录指向的文件：
                      <code class="missing-file">{{ issue.image.file_name || "（未知）" }}</code>
                      <br />
                      文件可能已被改名、移动或删除。若刚改过名，
                      系统会把它当成新图重新处理，这条通知可以直接「忽略」。
                    </div>
                  </div>
                </div>
                <div v-else class="no-img">
                  <div>
                    <div class="no-img-title">没有关联图片</div>
                    <div class="no-img-hint">{{ issue.no_image_hint || "" }}</div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- ===== 中间：异常订单（可编辑） ===== -->
          <div class="col-mid">
            <div class="box form-box">
              <div class="box-h">
                异常订单
                <span v-if="issue.image?.id" class="right">带 <b class="req">*</b> 为必填</span>
              </div>
              <div class="box-b form-area">
                <div class="form-scroll">
                  <!--
                    有图片：按 ALIGN_ROWS 顺序渲染，与右侧栏严格逐行对应。
                    ⚠ 这里**不再用 el-form-item**：它的内部结构（label padding、
                      content 高度、margin 叠加）无法与右侧纯文本行精确等高，
                      实测会逐行累积 6~7px 偏差。改用和右侧**完全相同的 DOM 结构**
                      （.align-row > label + control），两边天然同高。
                  -->
                  <el-form v-if="issue.image?.id" :model="form" size="small">
                    <div class="form-col">
                      <div
                        v-for="r in ALIGN_ROWS"
                        :key="r.key"
                        class="align-row"
                        :data-key="r.key"
                      >
                        <label class="align-label">
                          {{ rowLabel(r) }}<span v-if="isRequired(r.key)" class="req"> *</span>
                        </label>
                        <!--
                          日期 / 起止时间：用户 2026-11-18 明确
                          「不要用时间日期组件，直接就用编辑框」。
                          → 用普通 el-input 直接编辑文本（`2026-11-08` / `2026-11-08 01:53:00`），
                            不弹日期选择面板。提交前由后端按原格式解析。
                        -->
                        <el-input-number
                          v-if="fieldType(r.key) === 'float' || fieldType(r.key) === 'int'"
                          v-model="form[r.key]"
                          :precision="fieldType(r.key) === 'int' ? 0 : 4"
                          :controls="false"
                          :min="0"
                          class="align-input"
                          placeholder="留空表示未知"
                        />
                        <el-input
                          v-else
                          v-model="form[r.key]"
                          class="align-input"
                          :placeholder="dateTimePlaceholder(r.key)"
                        />
                      </div>
                    </div>

                    <div class="note-row">
                      <label class="align-label">处理备注（可留空，记入通知的处理说明）</label>
                      <el-input v-model="note" placeholder="例如：截图无年份，按票据确认为 2026 年" />
                    </div>
                  </el-form>

                  <!-- 无图片：只留备注 + 指引 -->
                  <div v-else class="no-form">
                    <p class="no-form-text">
                      这是一条「未识别版式」提示
                      （当前版本不再产生此类通知）。
                    </p>
                    <p class="no-form-text">
                      当前解析不依赖识别规则，没有待确认规则需要处理。
                      这张图如果不重要，直接点「忽略」即可。
                    </p>
                    <el-form label-position="top" size="small">
                      <el-form-item label="处理备注">
                        <el-input v-model="note" placeholder="例如：无需处理" />
                      </el-form-item>
                    </el-form>
                  </div>
                </div>

                <div class="btnrow">
                  <el-button
                    v-if="issue.image?.id"
                    type="primary"
                    :loading="saving"
                    @click="submitReview"
                  >确认修正并入库</el-button>
                  <el-button v-else @click="goRules">忽略此通知</el-button>
                  <span class="grow" />
                  <el-button @click="ignoreRow(current, true)">忽略此条</el-button>
                  <el-button @click="reviewVisible = false">关闭</el-button>
                </div>
              </div>
            </div>
          </div>

          <!-- ===== 右侧：原始充电订单（只读） ===== -->
          <div class="col-right">
            <div class="box exist-box">
              <div class="box-h">
                <!-- 用户要求：标题为「充电订单#ID」，ID 动态显示 -->
                <span v-if="existingOrder">充电订单 #{{ existingOrder.id }}</span>
                <span v-else>原始充电订单</span>
                <span class="right">只读</span>
              </div>
              <div class="box-b">
                <div v-if="existingOrder" class="exist-scroll">
                  <!--
                    逐行对应：行顺序与中间栏 ALIGN_ROWS 完全一致（用户 2026-11-18）。
                    中间栏没有的字段（实付/单价/备注）追加在最后，明确标出来。
                  -->
                  <div
                    v-for="f in existFields"
                    :key="f.key"
                    class="exist-row"
                    :data-key="f.key"
                    :class="{ 'is-diff': isFieldDiff(f.key), 'is-extra': !f.inMid }"
                    :title="f.inMid ? '' : '中间栏没有这个字段'"
                  >
                    <span class="exist-label">{{ f.label }}</span>
                    <span class="exist-value">
                      <template v-if="f.value !== null && f.value !== undefined && f.value !== ''">
                        {{ f.value }}
                      </template>
                      <span v-else class="exist-empty">—</span>
                    </span>
                  </div>
                  <p class="exist-hint">
                    <b class="diff-hint">黄色高亮</b> = 与中间「识别值」不一致，请重点核对；
                    <span class="dash-hint">斜体</span> = 中间栏没有这个字段。
                  </p>
                </div>
                <div v-else class="no-img">
                  <div>
                    <div class="no-img-title">没有可对照的已有订单</div>
                    <div class="no-img-hint">
                      库里没有与该截图匹配的充电记录（订单号未命中，也不是疑似重复）。
                      直接按中间表单修正后入库即可。
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </el-dialog>

    <!--
      通知详情（用户 2026-11-18）
      --------------------------
      点击「识别时间」打开。样式与「通知与异常」页的 el-dialog 一致
      （align-center、640px、el-descriptions 单列描边）。
      内容 = 原通知字段 + 原先挤在「异常原因」列里的补充说明（月份 / 与哪条重复）。
    -->
    <el-dialog v-model="detailVisible" title="通知详情" width="640px" align-center>
      <!--
        ⚠ label-width 必须显式给：
          不给的话 Element 会把标签列压到最窄，中文被逐字竖排
          （实测出现「标/题」「异/常/原/因」竖着排），非常难看。
      -->
      <el-descriptions v-if="detailRow" :column="1" border size="small" label-width="96px">
        <el-descriptions-item label="ID">{{ detailRow.notification_id }}</el-descriptions-item>
        <el-descriptions-item label="标题">{{ detailRow.title }}</el-descriptions-item>
        <el-descriptions-item label="异常原因">
          <span class="pill" :class="causeClass(detailRow)">
            {{ causeLabel(detailRow.category) }}
          </span>
          <span v-if="causeDetail(detailRow)" class="cause-detail">
            {{ causeDetail(detailRow) }}
          </span>
        </el-descriptions-item>
        <el-descriptions-item label="详细说明">
          {{ detailRow.message || "—" }}
        </el-descriptions-item>
        <el-descriptions-item label="类型">{{ typeLabel(detailRow.image_type) }}</el-descriptions-item>
        <el-descriptions-item label="严重程度">{{ severityLabel(detailRow.severity) }}</el-descriptions-item>
        <el-descriptions-item label="处理状态">{{ detailStatusLabel(detailRow.status) }}</el-descriptions-item>
        <el-descriptions-item label="识别时间">{{ dateTime(detailRow.created_at) }}</el-descriptions-item>
        <el-descriptions-item label="文件名">
          <span v-if="detailRow.has_image">{{ detailRow.file_name || "—" }}</span>
          <span v-else class="no-file">无关联图片（来自识别规则建议）</span>
        </el-descriptions-item>
        <el-descriptions-item label="疑似重复">
          <template v-if="detailRow.duplicate_records && detailRow.duplicate_records.length">
            <div
              v-for="d in detailRow.duplicate_records"
              :key="d.record_id"
              class="dup-detail-row"
            >
              <a
                href="javascript:void(0)"
                class="dup-link"
                @click="goToRecord(d)"
              >充电记录 #{{ d.record_id }}</a>
              <span class="dup-meta">{{ dupTitle(d).replace("\n", "　") }}</span>
            </div>
          </template>
          <span v-else>—</span>
        </el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 原图查看：用 el-image 的全屏查看器（用户 2026-11-17）
         原来是 el-dialog 包一个 img，和「识别特征管理」页的交互不一致。
         改成和那边一样的 el-image + preview-src-list：
           * 全屏黑底、可滚轮缩放、可拖拽
           * 点图片外区域关闭（hide-on-click-modal）
           * 工具栏在左侧竖排（见 styles/admin.css 的 el-image-viewer 覆盖）
         `previewVisible` 仍由外部控制：点「原图」按钮或点弹窗里的图片都会打开。 -->
    <el-image
      v-if="previewVisible && previewSrc"
      ref="previewImageRef"
      :src="previewSrc"
      :preview-src-list="[previewSrc]"
      :initial-index="0"
      fit="contain"
      preview-teleported
      :hide-on-click-modal="true"
      class="preview-trigger"
      @close="closePreview"
    />
  </div>
</template>

<script setup>
import { computed, h, inject, nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";

import { ocrIssueApi, releaseBlobUrl } from "@/api";
import TablePager from "@/components/TablePager.vue";
import MobilePager from "@/mobile/MobilePager.vue";
import { dateTime } from "@/utils/table";
import { computeColumnWidths, currentFontScale } from "@/utils/autowidth";
import { categoryLabel, severityLabel } from "@/utils/notificationLabels";

const router = useRouter();
const route = useRoute();

const loading = ref(false);
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(30);
const isMobile = inject("adminIsMobile", ref(false));
const mobilePages = computed(() =>
  Math.max(1, Math.ceil((total.value || 0) / (pageSize.value || 30))),
);

function onMobilePage(next) {
  page.value = next;
  load();
  window.scrollTo({ top: 0, behavior: "smooth" });
}
const stats = reactive({ pending: 0, duplicate: 0, done_this_week: 0 });

const filters = reactive({ status: "pending", category: "", keyword: "" });

/**
 * 类别中文名 —— 统一走共享表（用户 2026-12-09）。
 *
 * 用户报：
 *   「OCR异常管理 ID 32 36 … 类别还显示英文」
 *   实际是 `charge_validation_failed` / `monthly_mismatch` 显示成了英文字段名。
 *
 * ⚠ 根因：本文件原来有一份**自己维护的局部表** `CATEGORY_LABELS`，
 *   只登记了 8 个类别：
 *       charge_ingest_failed / charge_duplicate / monthly_month_missing /
 *       monthly_exists / monthly_fee_mismatch / ocr_recognition /
 *       fuel_ingest_failed / fuel_time_missing / fuel_duplicate
 *   漏了后来新增的 charge_validation_failed、monthly_mismatch、soc_corrected，
 *   于是 `CATEGORY_LABELS[c] || c` 兜底把英文原样显示了。
 *
 *   而且这份局部表和共享的 `utils/notificationLabels.js` **措辞还不一致**：
 *       局部：charge_ingest_failed → 「缺少核心字段」
 *       共享：charge_ingest_failed → 「入库失败」
 *   同一个类别在两个页面显示不同说法，更容易让人以为是两个问题。
 *
 * ✅ 修法：删掉局部表，改用共享的 `categoryLabel()`。
 *   以后新增类别只改 `notificationLabels.js` 一处，两个页面同时生效。
 */
/**
 * 会进入「OCR 异常管理」的类别（与后端 `OCR_ISSUE_CATEGORIES` 一一对应）。
 *
 * ⚠ 为什么要写死这份清单：
 *   下拉框只该列「本页面可能出现的原因」。
 *   如果直接拿共享表的全部 key，会出现「入库成功」「系统异常」这类
 *   永远不进本页的选项，选了也查不到东西。
 *
 *   后端 `routers/ocr.py::OCR_ISSUE_CATEGORIES` 是权威定义，
 *   这里保持同步（`test_notification_routing.py` 会校验两边一致）。
 */
const OCR_ISSUE_CATEGORY_VALUES = [
  "charge_ingest_failed",
  "charge_duplicate",
  "charge_validation_failed",
  "monthly_month_missing",
  "monthly_exists",
  "monthly_fee_mismatch",
  "monthly_mismatch",
  "ocr_recognition",
  "fuel_ingest_failed",
  "fuel_time_missing",
  "fuel_duplicate",
];

function causeLabel(c) {
  return categoryLabel(c);
}

/** 图片业务类型的中文名与配色（充电订单 / APP 月报 / 加油机照片）。 */
const TYPE_LABELS = {
  charge: "充电订单",
  monthly: "APP 月报",
  fuel: "加油机照片",
};

function typeLabel(imageType) {
  return TYPE_LABELS[imageType] || "充电订单";
}

function typeClass(imageType) {
  if (imageType === "monthly") return "o";
  if (imageType === "fuel") return "f";
  return "c";
}

/**
 * 「异常原因」下拉的选项（用户 2026-12-09）。
 *
 * ⚠ 数据源换成后端返回的**全部类别**（`/api/ocr/issues` 的 categories），
 *   而不是前端写死的局部表 —— 原来那份只登记 8 个，
 *   后来新增的 3 个（charge_validation_failed / monthly_mismatch / soc_corrected）
 *   在筛选下拉里根本选不到。
 *   中文名统一由共享的 `categoryLabel()` 出。
 */
const categoryOptions = computed(() =>
  // 只列「走 OCR 异常管理」的那些类别，否则下拉里会出现
  // 入库成功、系统异常这种根本不会进这个页面的选项。
  OCR_ISSUE_CATEGORY_VALUES.map((value) => ({
    value,
    label: categoryLabel(value),
  })),
);

/**
 * 疑似重复候选的悬停说明（用户 2026-11-18）。
 * 例：「26.91 元、27.7477 度、2025-11-21  命中：total_amount、energy_kwh」
 */
/**
 * 跳到后台「充电数据管理」并定位到某条记录（用户 2026-11-18）。
 *
 * ⚠ 用 router.push 走同标签页，不用 `target="_blank"`：
 *   后台令牌存在 sessionStorage，新标签页拿不到 → 会要求重新输密码。
 *   用户原话：「点击跳转 ... 时候还要输入一次后台密码？太麻烦了。」
 */
function goToRecord(d) {
  if (!d || !d.record_id) return;
  router.push({ path: "/charging", query: { id: d.record_id } });
}

/**
 * 打开「通知详情」弹窗（用户 2026-11-18）。
 *
 * 触发方式：点表格里的「识别时间」。
 * 数据直接取当前行（列表接口已返回全部所需字段），不再多打一次接口。
 */
function openDetail(row) {
  detailRow.value = row;
  detailVisible.value = true;
}

/** 状态中文名（与「通知与异常」页同一套说法） */
function detailStatusLabel(s) {
  return ({ pending: "未处理", processing: "处理中", resolved: "已处理", ignored: "已忽略" })[s] || s || "—";
}

/**
 * 标题里是否已经包含类别名（用于判断要不要再拼一次类别名）。
 *
 * 背景：`title` 与 `causeLabel` 有时高度重合，拼起来就重复两次：
 *   #6  title="充电订单疑似重复，未入库"  causeLabel="疑似重复"
 *       → 直接拼会得到「充电订单，未入库·充电订单疑似重复，未入库」
 *   #5  title="发现未识别版式，已生成待确认规则「待确认版式 1113」"
 *       causeDetail 又从 title 剥出「发现，已生成待确认规则…」
 *       → 再拼标题就整句出现两遍
 */
function _titleCoversLabel(row) {
  const title = String(row.title || "");
  const label = causeLabel(row.category);
  return !!(label && title.includes(label));
}

/**
 * 「通知详情」列要显示的**一句话摘要**（用户 2026-11-18，二次修正）。
 *
 * 去重规则（顺序判断，命中即停）：
 *   1. 有补充说明且标题**不含**该说明 → 「说明 · 标题」
 *   2. 标题已含类别名 / 补充说明 → 直接整条标题（不要重复拼）
 *   3. 其余 → 「类别名 · 标题」
 *
 * 目标：每行只显示一次完整语义，不出现同一句话两遍。
 */
function detailSummary(row) {
  const title = String(row.title || "").trim();
  const d = causeDetail(row);
  const label = causeLabel(row.category);

  // 标题已经把说明包含进去了 → 只显示标题
  if (d && title.includes(d)) return title;

  // 标题已含类别名 → 标题本身信息就够，不再前置类别名
  if (_titleCoversLabel(row)) return title;

  // 标题不含类别名：按「说明 · 标题」或「类别名 · 标题」组装
  const head = d || label;
  if (!head) return title;
  return title ? `${head} · ${title}` : head;
}

/**
 * 「通知详情」列的悬停全文（用户 2026-11-18）。
 * 把摘要、重复对象、文件名拼成一段，方便不看弹窗时也能看全。
 */
function detailText(row) {
  const parts = [detailSummary(row)];
  if (row.duplicate_records && row.duplicate_records.length) {
    parts.push("与 " + row.duplicate_records.map((x) => `充电记录 #${x.record_id}`).join("、") + " 重复");
  }
  if (row.has_image && row.file_name) parts.push(row.file_name);
  return parts.filter(Boolean).join("　");
}

function dupTitle(d) {
  const bits = [];
  if (d.total_amount != null) bits.push(`${d.total_amount} 元`);
  if (d.energy_kwh != null) bits.push(`${d.energy_kwh} 度`);
  if (d.charge_date) bits.push(d.charge_date);
  let s = bits.join("、") || `充电记录 #${d.record_id}`;
  if (d.matched_fields && d.matched_fields.length) {
    s += `　命中：${d.matched_fields.join("、")}`;
  }
  return `${s}\n点击在新标签页打开该记录的编辑页`;
}


/**
 * 「异常原因」列类别标签后面的补充说明（用户 2026-11-18）。
 *
 * 用途很窄：**只补「类别名里看不出来、但人工需要知道」的那一点信息**。
 * 目前只有两类需要：
 *   · monthly_exists  → 是哪个月（2026-01 / 2026-06）
 *   · yearly 类同理
 *
 * ⚠ 不要做成「从 title 里统一剥掉类别名」的通用逻辑 —— 试过，会剥出
 *   半句话（`#5` 剥出「发现，已生成待确认规则…」），再和标题拼就整句重复。
 *   所以这里**只对明确需要的类别取明确字段**，其余一律返回空。
 */
function causeDetail(row) {
  const title = String(row.title || "").trim();
  if (!title) return "";

  // 月报已存在 / 年月缺失：取 YYYY-MM
  if (row.category === "monthly_exists" || row.category === "monthly_month_missing") {
    const m = /(\d{4})-(\d{2})/.exec(title);
    return m ? m[0] : "";
  }
  // 其它类别：类别标签已经足够表达，不再补说明
  return "";
}



const fontScale = ref(currentFontScale());

/**
 * 识别时间 / 类型 / 异常原因 三列的**真实内容宽度**（用户 2026-11-18）。
 *
 * 为什么不用 `min-width`：el-table 的 min-width 只是下限，剩余空间会在所有
 * min-width 列之间**均分**，导致列被拉宽、留大片空白（用户截图指出来的问题）。
 * 这里改成和其它列表页一样：用 `computeColumnWidths` 量出实际像素，
 * 写进 `width`。三列定死后，剩下的宽度自然全给「通知详情」。
 *
 * 依赖 `rows`：翻页/筛选后内容变了要重算（时间字符串定长，其实不会变，
 * 但类型/原因的最长词可能随数据变化）。
 */
const autoWidths = computed(() => {
  const list = rows.value || [];

  // ⚠ 用 try/catch 兜住：`computeColumnWidths` 内部要 `getComputedStyle`
  //   量文字宽度，一旦在渲染期抛错，整个 el-table 会**静默不渲染**
  //   （实测现象：.table-scroll 有内容但 el-table 数量为 0，页面看起来"空白"）。
  //   列宽算不出来是小事，表格渲染不出来是大事 —— 必须兜底。
  try {
    const probe = list.map((r) => ({
      __time: dateTime(r.created_at) || "",
      __type: typeLabel(r.image_type) || "",
      __cause: causeLabel(r.category) || "",
    }));

    const w = computeColumnWidths(
      [
        { prop: "__time", label: "识别时间" },
        { prop: "__type", label: "类型" },
        { prop: "__cause", label: "异常原因" },
      ],
      probe,
      { fontScale: fontScale.value, maxWidth: 260 },
    );

    return {
      __time: w.__time || Math.ceil(96 * fontScale.value),
      // 类型 / 异常原因显示的是**带边框的 pill 标签**，不是纯文字：
      // 除了文字宽度还要算 padding(8*2) + border(1*2) + 圆角余量，
      // 否则「APP月报」会被挤成竖排（实测踩过）。
      __type: Math.max(w.__type || 0, 0) + Math.ceil(26 * fontScale.value),
      __cause: Math.max(w.__cause || 0, 0) + Math.ceil(26 * fontScale.value),
    };
  } catch (err) {
    console.error("[OCR异常管理] 列宽计算失败，回退默认宽度", err);
    const s = fontScale.value || 1;
    return {
      __time: Math.ceil(150 * s),
      __type: Math.ceil(90 * s),
      __cause: Math.ceil(100 * s),
    };
  }
});

/**
 * 「异常原因」标签的配色 —— **按严重等级统一**（用户 2026-11-18）。
 *
 * 用户原话：「未识别版式 没有背景颜色，和上面 3 个原因显示风格不统一，
 *            我建议你按严重等级统一加上背景颜色。」
 *
 * 之前是按 category 逐个写死：`ocr_recognition` 走 gray，而 gray 的样式
 * 几乎是透明的，看起来像"没有背景"。现在改为**只看 severity**：
 *   error   → 红
 *   warning → 琥珀
 *   info    → 蓝
 * 这样任何类别都自动有底色，不会再出现某个类别"裸奔"。
 */
function causeClass(row) {
  const sev = (row && row.severity) || "warning";
  if (sev === "error") return "red";
  if (sev === "info") return "blue";
  return "amber";
}

/**
 * 操作列宽度（用户 2026-11-18：「4 个按钮间隔缩短到一个字宽度」）。
 *
 * 换算口径 —— 必须与 CSS 里的 `.cell-actions` 一致，否则列宽和实际占位对不上：
 *   按钮文字总宽 + gap(12px，一字) × 3 + 单元格左右 padding(24) + 余量
 *
 * 注意：**不改** `autowidth.js` 里的全局常量，因为 `computeActionWidth`
 * 被 5 个页面共用，改全局会影响别人。这里做页面级换算。
 */
const actionWidth = computed(() => {
  const fs = 12 * (fontScale.value || 1);
  // 4 个按钮都是 2 个汉字
  const textW = 2 * fs * 4;
  const gap = fs * 3;          // 3 个间隔，每个一字宽
  const pad = 24;              // el-table 单元格左右 padding
  const slack = 10;            // 余量（fixed 列阴影等）
  return Math.ceil(textW + gap + pad + slack);
});

// ---------------------------------------------------------------------------
// 列表
// ---------------------------------------------------------------------------
async function load() {
  loading.value = true;
  try {
    const data = await ocrIssueApi.list({
      status: filters.status || "pending",
      category: filters.category || null,
      keyword: filters.keyword || null,
      page: page.value,
      page_size: pageSize.value,
    });
    rows.value = data.items || [];
    total.value = data.meta?.total ?? 0;
    Object.assign(stats, data.stats || {});
    // 通知侧边栏刷新角标（用户 2026-11-22：之前角标只在挂载时拉一次，
    // 处理完一条异常后数字不变，看着像"丢了"）
    window.dispatchEvent(new CustomEvent("byd:badge-refresh"));
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function reload() {
  page.value = 1;
  load();
}

/**
 * 每页条数变化：回到第 1 页再拉数据。
 * TablePager 会先通过 v-model:page-size 写完 pageSize，这里只负责重置页码 + 加载
 * （与 AdminCharging / AdminFuel / AdminMonthly 的写法一致）。
 */
function onSizeChange() {
  page.value = 1;
  load();
}

function doReset() {
  filters.status = "pending";
  filters.category = "";
  filters.keyword = "";
  reload();
}

/**
 * 切换「状态」筛选 → 立刻重新加载（回到第 1 页）。
 *
 * 用户 2026-11-18：「选中这 3 个，下面的通知没有任何变化」
 * 根因：第一版状态下拉没绑 @change，切换后不会发请求。
 * 状态是"视图切换"（待处理 / 已忽略 / 全部），必须即时生效，
 * 不像「原因 / 关键字」那样需要点「查询」。
 */
function onStatusChange() {
  reload();
}

onMounted(async () => {
  await load();
  await locateFromQuery();
});

/**
 * 支持从「通知与异常」的关联流水一键跳过来定位（用户 2026-11-18）。
 *
 * 跳转形如 `/ocr-issues?notification=8`：这里读 query，
 * 找到对应行就直接打开「处理」弹窗，省得人工在列表里翻。
 *
 * ⚠ 若该通知已不在待处理列表（已处理/已忽略），给出明确提示，
 *   而不是静默什么都不做 —— 否则用户会以为跳转坏了。
 */
async function locateFromQuery() {
  const raw = Number(route.query.notification);
  if (!Number.isInteger(raw) || raw <= 0) return;

  const hit = rows.value.find((r) => r.notification_id === raw);
  if (hit) {
    openReview(hit);
    return;
  }

  // 不在当前页：按通知 ID 精确查一次，再判断是不是已经处理过
  try {
    const detail = await ocrIssueApi.detail(raw);
    if (detail) {
      openReview({ notification_id: raw });
      return;
    }
  } catch {
    // 落到下面的提示
  }
  ElMessage.info(`通知 #${raw} 不在待处理列表中（可能已处理或已忽略）`);
}

// ---------------------------------------------------------------------------
// 处理弹窗
// ---------------------------------------------------------------------------
const reviewVisible = ref(false);
// 通知详情弹窗（用户 2026-11-18：点「识别时间」打开）
const detailVisible = ref(false);
const detailRow = ref(null);
const detailLoading = ref(false);
const saving = ref(false);
const current = ref(null);
const issue = ref({});
const form = reactive({});
const parsed = ref({});
const note = ref("");

const reviewTitle = computed(() => {
  const t = typeLabel(issue.value.image?.image_type);
  return `处理异常 · ${t} #${current.value?.notification_id ?? ""}`;
});

const fieldDefs = computed(() => issue.value.field_defs || []);

/**
 * 日期/时间类字段（提交前要按后端格式规整）。
 */
const DATE_KEYS = new Set(["charge_date", "start_time", "end_time"]);

/**
 * 日期 / 起止时间输入框的占位提示（用户 2026-11-18：这些字段也用普通编辑框）。
 *
 * 不给日期选择器，用户就要自己按格式敲，所以 placeholder 必须写清格式，
 * 否则很容易录成 `2026/11/8`、`11-08` 这类后端解析不了的形式。
 */
function dateTimePlaceholder(key) {
  if (key === "charge_date") return "格式 YYYY-MM-DD，例如 2026-11-08";
  if (key === "start_time" || key === "end_time") {
    return "格式 YYYY-MM-DD HH:mm:ss，例如 2026-11-08 01:53:00";
  }
  return "留空表示未知";
}

/**
 * 提交前把日期/时间字段规整成后端认的格式。
 *
 * 用户直接敲文本后，常见输入有：
 *   `2026-11-8`（月日没补零）、`2026/11/08`（斜杠）、`2026-11-08 1:53`（时分没补零）
 * 后端 `datetime.fromisoformat()` 只认 `YYYY-MM-DD[ HH:MM[:SS]]`，
 * 这里做**保守规整**（只补零、换分隔符，不改日期本身），
 * 规整不出来就原样传，让后端报错 —— 绝不猜。
 */
function normalizeDateText(key, raw) {
  let v = String(raw ?? "").trim();
  if (!v) return v;
  v = v.replace(/[/.]/g, "-").replace(/\s+/g, " ");
  const m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$/.exec(v);
  if (!m) return v;
  const [, y, mo, d, h, mi, s] = m;
  const pad = (x) => String(x).padStart(2, "0");
  let out = `${y}-${pad(mo)}-${pad(d)}`;
  if (key !== "charge_date" && h !== undefined) {
    out += ` ${pad(h)}:${pad(mi)}:${pad(s ?? 0)}`;
  }
  return out;
}

/**
 * 「异常订单」栏的字段元信息查询（用户 2026-11-18 两栏对齐重构）。
 *
 * 中间栏不再遍历后端 `field_defs`（它的顺序和右侧对不上），
 * 改为按 `ALIGN_ROWS` 顺序渲染，这里只负责从 `field_defs` 里取元信息。
 */
function _defOf(key) {
  return fieldDefs.value.find((f) => f.key === key);
}
function fieldType(key) {
  const d = _defOf(key);
  return d ? d.type : "text";
}
function isRequired(key) {
  const d = _defOf(key);
  return !!(d && d.required);
}
function rowLabel(r) {
  const d = _defOf(r.key);
  return d ? d.label : r.label;
}

/**
 * 「异常订单」栏要渲染的可编辑字段（用户 2026-11-18）。
 *
 * 用户原话：「中间：异常订单 … 保留可编辑的订单数据。**删除时间日期显示组件**。
 *            精简不必要的展示内容。」
 *
 * 所以这里把 `date` / `datetime` 类型的字段整体剔掉 —— 日期与起止时间
 * 已经在右侧「原始充电订单」里以只读形式展示，中间栏不再重复。
 */
const editableFieldDefs = computed(() =>
  fieldDefs.value.filter((f) => f.type !== "date" && f.type !== "datetime"),
);

/** 右侧「原始充电订单」数据（后端 existing 字段） */
const existingOrder = computed(() => {
  const ex = issue.value.existing;
  if (!ex || ex.type !== "charging_order") return null;
  return { id: ex.id, fields: ex.fields || {} };
});

/**
 * 「异常订单」与「充电订单 #ID」的**统一行定义**（用户 2026-11-18）。
 *
 * 用户原话：「异常订单 和 充电订单#1 组件布局尽量一致，每行左右对应，
 *            方便一眼查看。」
 *
 * 做法：两栏共用同一份 `ALIGN_ROWS` 顺序与同一套行高，右侧按 `key` 取值。
 * 这样第 N 行左右**必然是同名字段**，不需要人眼来回找。
 *
 * ⚠ 顺序就是展示顺序，改动会影响两栏对齐 —— 加字段请成对加。
 */
const ALIGN_ROWS = [
  { key: "charge_date", label: "日期" },          // 中间：只读展示（不提供编辑组件）
  { key: "total_amount", label: "订单总额(元)" },
  { key: "energy_kwh", label: "充电电量(度)" },
  { key: "start_time", label: "开始时间" },        // 同上，只读展示
  { key: "end_time", label: "结束时间" },
  { key: "order_no", label: "订单编号" },
  { key: "electricity_fee", label: "电费(元)" },
  { key: "service_fee", label: "服务费(元)" },
  { key: "station_name", label: "充电站" },
  { key: "charger_id", label: "电桩编号" },
  { key: "start_soc", label: "开始 SOC(%)" },
  { key: "end_soc", label: "结束 SOC(%)" },
  { key: "duration_minutes", label: "充电时长(分钟)" },
];

/** 右侧「原始充电订单」的补充行（中间栏没有对应字段，追加在最后） */
const EXTRA_ROWS = [
  { key: "paid_amount", label: "实付(元)" },
  { key: "unit_price", label: "单价(元/kWh)" },
  { key: "note", label: "备注" },
];

const existFields = computed(() => {
  const ex = existingOrder.value;
  if (!ex) return [];

  const fmt = (key, v) => {
    if (v === null || v === undefined || v === "") return null;
    if (key === "start_time" || key === "end_time") {
      return String(v).replace("T", " ").slice(0, 16);
    }
    if (key === "charge_date") return String(v).slice(0, 10);
    return v;
  };

  // 先按 ALIGN_ROWS 出一遍（与中间栏严格同行），再追加中间栏没有的字段
  return [...ALIGN_ROWS, ...EXTRA_ROWS].map(({ key, label }) => ({
    key,
    label,
    value: fmt(key, ex.fields[key]),
    // 该行在中间栏有没有对应输入框（决定要不要显示「无对照字段」占位）
    inMid: ALIGN_ROWS.some((r) => r.key === key),
  }));
});

/**
 * 该字段在「识别值」与「已有订单」之间是否不一致 —— 用于高亮，提醒人工核对。
 * 没有识别值或没有已有值时不算差异（无从比较）。
 */
function isFieldDiff(key) {
  const ex = existingOrder.value;
  if (!ex) return false;
  const a = parsed.value?.[key];
  const b = ex.fields?.[key];
  if (a === undefined || a === null || a === "") return false;
  if (b === undefined || b === null || b === "") return false;
  const na = Number(a);
  const nb = Number(b);
  if (Number.isFinite(na) && Number.isFinite(nb)) {
    return Math.abs(na - nb) > 0.0001;
  }
  return String(a).trim() !== String(b).trim();
}

const engineName = computed(() => "RapidOCR");
const confidenceText = computed(() => {
  const c = issue.value.ocr_confidence;
  return c == null ? "—" : Number(c).toFixed(2);
});

/**
 * 加载失败的原图（image_id → true）。
 *
 * 用户 2026-11-18：「点原图或者处理的时候 图片框不能只显示个占位符，
 *                   要有无法找到文件的提示」。
 * 原图接口在文件不存在时返回 404，浏览器只会显示破图图标 ——
 * 用户看不出是"文件没了"还是"页面卡了"。
 * 这里用 @error 记录哪张图加载失败，模板里换成明确的文字提示。
 */
const failedImages = reactive({});
const previewVisible = ref(false);
const previewSrc = ref("");
const previewImageRef = ref(null);
const previewCache = reactive({});
let previewTicket = 0;

/** 删除确认框使用纯文本 / VNode，文件名只作为文本节点渲染。 */
function deleteConfirmMessage(hasImage, fileName, onToggle) {
  const lines = [
    h("div", "确定删除这条异常吗？该异常通知会从列表移除，不可恢复。"),
    h("div", { style: "margin-top:6px;color:#8b99a8" }, "已入库的业务数据不受影响。"),
  ];
  if (hasImage) {
    lines.push(
      h("label", { style: "display:flex;align-items:center;gap:6px;margin-top:12px;cursor:pointer" }, [
        h("input", {
          type: "checkbox",
          "aria-label": "同时删除这张图片",
          style: "cursor:pointer",
          onChange: (event) => onToggle(event.target.checked),
        }),
        h("span", "同时删除这张图片"),
      ]),
      h("div", { style: "margin-top:4px;font-size:12px;color:#8b99a8" }, [
        h("span", String(fileName || "")),
        h("br"),
        "不勾选时只删这条异常，图片仍保留在磁盘上。",
      ]),
    );
  } else {
    lines.push(h("div", { style: "margin-top:10px;color:#8b99a8;font-size:12px" }, "这条异常没有关联图片，直接删除即可。"));
  }
  return h("div", { style: "line-height:1.7" }, lines);
}

/** 用管理令牌取回原图；blob: 地址才是模板的图片源，令牌不进 URL。 */
async function ensurePreview(row) {
  const nid = row?.notification_id;
  if (!nid) return "";
  if (previewSrc.value && previewCache.nid === nid) return previewSrc.value;
  const ticket = ++previewTicket;
  try {
    const data = await ocrIssueApi.detail(nid);
    if (!data?.image?.file_name) {
      failedImages[nid] = true;
      return "";
    }
    const url = await ocrIssueApi.issueImageBlob(nid);
    if (ticket !== previewTicket) {
      releaseBlobUrl(url);
      return "";
    }
    releaseBlobUrl(previewSrc.value);
    previewSrc.value = url;
    previewCache.nid = nid;
    failedImages[nid] = false;
    return url;
  } catch (error) {
    if (ticket === previewTicket) {
      failedImages[nid] = true;
      ElMessage.error(error.message || "原图加载失败");
    }
    return "";
  }
}

function closePreview() {
  previewVisible.value = false;
  previewTicket += 1;
  releaseBlobUrl(previewSrc.value);
  previewSrc.value = "";
  previewCache.nid = null;
}

onBeforeUnmount(closePreview);

function onImageError(imageId) {
  if (imageId != null) failedImages[imageId] = true;
}
const ocrLineCount = computed(() => {
  const t = issue.value.ocr_text || "";
  return t ? t.split("\n").filter((x) => x.trim()).length : 0;
});

/**
 * 取异常对应的原图地址（用户 2026-11-22）。
 *
 * 原来用 `ocrApi.imageUrl(imageId)`，走 `/ocr/images/{id}/file`，
 * 依赖 image_records 表。现在改用 `/ocr/issues/{id}/file`：
 * 后端直接读 notifications.file_path，不依赖任何图片表。
 *
 * @param {number} notificationId 异常通知 id
 */
const imageSrc = computed(() =>
  previewSrc.value && previewCache.nid === issue.value?.notification_id ? previewSrc.value : "",
);

/** 当前要全屏查看的图片地址（由 el-image 的 preview-src-list 消费） */
/**
 * 全屏查看器的图片来源。
 *
 * 2026-11-22 修 bug：原来只读 `issue.value.notification_id`，
 * 但 `openImage()` 里会把 `issue.value` 覆盖成 `{ image: {...} }`（没有 notification_id），
 * 于是 previewSrc 变成空串 → **点「原图」没反应**。
 *
 * 现在优先用 `current`（openImage 里设置的那一行），
 * 它在两条入口下都一定有 notification_id：
 *   · 表格「操作 → 原图」→ current = row
 *   · 处理弹窗里点图片    → current 由 openReview 设置
 */

/**
 * 点「原图」按钮 → 用 el-image 的全屏查看器打开（用户 2026-11-17）。
 *
 * 以前是弹 el-dialog 塞一张图；现在改成和「识别特征管理」页一致的
 * `el-image-viewer__wrapper`（全屏黑底、可缩放、点外部关闭）。
 *
 * 实现要点：查看器由 `el-image` 的 `preview-src-list` 驱动，但**不会自动打开**，
 * 必须拿到组件实例调 `showPreview()`（Element Plus 暴露的官方方法）。所以先让 `v-if` 渲染出 el-image，
 * `nextTick` 后再触发。
 */
async function openImage(row) {
  // 2026-11-22：改用通知 id 取图（不依赖 image_records.id）
  if (!row.notification_id) return;
  current.value = row;

  // 点「原图」前先确认文件还在（用户 2026-11-19）：
  //
  // 用户反馈：「操作列 原图 弹窗忘记加这个提示了」。
  // 之前只有「处理」弹窗里的图片框做了加载失败提示，
  // 而表格「操作 → 原图」直接把 el-image 全屏打开 ——
  // 文件不存在时用户看到的是一个**全黑的全屏查看器**，比破图图更迷惑。
  //
  // 所以这里先 HEAD 探测一次：能加载才弹查看器，否则直接提示 + 不发请求。
  const url = await ensurePreview(row);
  if (!url) {
    ElMessageBox.alert(
      `找不到原图文件：${row.file_name || "（未知）"}\n\n` +
        "文件可能已被改名、移动或删除。\n" +
        "若刚改过名，系统会把它当成新图重新处理，这条通知可以直接「忽略」。",
      "无法打开原图",
      { type: "warning", confirmButtonText: "知道了" },
    ).catch(() => {});
    return;
  }

  previewVisible.value = true;
  await nextTick();
  previewImageRef.value?.showPreview?.();
}

/**
 * 探测一张图能不能加载（不弹查看器）。
 *
 * 用 `Image` 对象加载：浏览器命中缓存时几乎零开销；
 * 文件不存在会触发 `onerror`（后端返回 404）。
 */
/** 打开「处理」弹窗里那张图的全屏查看（点图片本身） */
async function openPreviewFromDialog() {
  if (!current.value?.notification_id) return;
  if (!(await ensurePreview(current.value))) return;
  previewVisible.value = true;
  await nextTick();
  previewImageRef.value?.showPreview?.();
}

async function openReview(row) {
  current.value = row;
  reviewVisible.value = true;
  detailLoading.value = true;
  Object.keys(form).forEach((k) => delete form[k]);
  note.value = "";
  closePreview();
  try {
    const data = await ocrIssueApi.detail(row.notification_id);
    // ⚠ 2026-12-08（用户报「ID27 点处理还是无法显示图片」）：
    //
    //   后端**详情**接口返回的是**嵌套结构**：
    //       { notification: {id, category, ...}, image: {...}, ... }
    //   而**列表**接口返回的是**扁平结构**（`notification_id` 在顶层）。
    //
    //   模板里一直用 `issue.notification_id`（顶层）——
    //   详情接口根本没有这个字段，于是：
    //       `issue.notification_id` → undefined
    //       → `v-if` 为假 → 走 `v-else` 分支 → 显示「没有关联图片」
    //
    //   图片没丢、接口也 200 有数据，纯粹是字段路径对不上。
    //
    //   这里把 `notification_id` 扁平化补回去，模板其余地方不用改。
    issue.value = {
      ...data,
      notification_id: data?.notification?.id ?? row.notification_id,
      // 顺带兜底：`image` 缺失时用列表行里的信息补，避免标题显示「—」
      image: data?.image ?? null,
    };
    if (data?.image?.file_name) await ensurePreview(row);
    parsed.value = data.parsed || {};
    // 用识别初值预填表单；只读字段（如机显单价）不进表单，避免被当成可写字段提交
    for (const f of data.field_defs || []) {
      if (f.type === "readonly") continue;
      const v = (data.parsed || {})[f.key];
      if (v === undefined || v === null) {
        form[f.key] = undefined;
        continue;
      }
      // 日期/时间现在是普通编辑框，把 ISO 的 `T` 换成空格，方便人工直接改
      // （`2026-11-08T01:53:00` → `2026-11-08 01:53:00`）
      form[f.key] = DATE_KEYS.has(f.key) ? normalizeDateText(f.key, v) : v;
    }
  } catch (error) {
    ElMessage.error(error.message);
    reviewVisible.value = false;
  } finally {
    detailLoading.value = false;
  }
}

async function submitReview() {
  if (!current.value) return;
  saving.value = true;
  try {
    const fields = {};
    for (const [k, v] of Object.entries(form)) {
      if (v === undefined || v === null || v === "") continue;
      // 日期/时间现在是普通编辑框，提交前按后端认的格式规整一次
      // （见 normalizeDateText 的说明：只补零/换分隔符，不改日期本身）
      fields[k] = DATE_KEYS.has(k) ? normalizeDateText(k, v) : v;
    }
    const res = await ocrIssueApi.review(current.value.notification_id, {
      fields,
      note: note.value || null,
    });
    ElMessage.success(res.message || "已入库");
    reviewVisible.value = false;
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}

// ---------------------------------------------------------------------------
// 忽略 / 删除
// ---------------------------------------------------------------------------
async function ignoreRow(row, fromDialog = false) {
  if (!row) return;
  try {
    await ElMessageBox.confirm(
      "忽略后这条异常会从「待处理」列表消失。" +
        "如果点错了，可以在上方把状态切到「已忽略」，点「恢复」找回来。",
      "忽略异常",
      { type: "warning", confirmButtonText: "忽略", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await ocrIssueApi.ignore(row.notification_id, { note: note.value || null });
    ElMessage.success("已忽略（可在「已忽略」视图里恢复）");
    if (fromDialog) reviewVisible.value = false;
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

/**
 * 把已忽略的异常恢复为待处理（用户 2026-11-18 要求）。
 *
 * 用户原话：「把 OCR 异常管理 通知ID8 点了忽略 然后再也找不到了。」
 * 误点一次就再也处理不了，必须给后悔药。
 */
async function restoreRow(row) {
  if (!row) return;
  try {
    await ocrIssueApi.restore(row.notification_id);
    ElMessage.success(`通知 #${row.notification_id} 已恢复为待处理`);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

/**
 * 删除一条 OCR 异常（用户 2026-11-22 合并后）。
 *
 * 用户原话：
 *   「我发现现在有 删除和删除通知2种，合并成一个，加入删除图片的复选框。」
 *
 * 现在的行为：
 *   · 只有一个「删除」按钮，不再随 has_image 变文案；
 *   · 确认框里给一个复选框「同时删除图片」，默认**不勾**（安全）；
 *   · 无论勾不勾，这条异常通知都会删掉（避免"删了图通知还在"的僵尸记录）。
 */
async function deleteRow(row) {
  const hasImage = Boolean(row.has_image ?? row.image_id);
  let dropChecked = false;
  const toggleDrop = (checked) => { dropChecked = checked; };

  try {
    await ElMessageBox.confirm(
      "delete-ocr-issue",
      "删除异常",
      {
        type: "error",
        confirmButtonText: "删除",
        cancelButtonText: "取消",
        // 确认框只渲染纯文本 / VNode；row.file_name 永远不作为 HTML 解析。
        message: deleteConfirmMessage(hasImage, row.file_name, toggleDrop),
      },
    );
  } catch {
    return;
  }

  try {
    const res = await ocrIssueApi.deleteIssue(row.notification_id, {
      dropImage: dropChecked,
      dropFile: dropChecked,
    });
    let msg = "已删除";
    if (res?.image_deleted) msg += "（含图片记录）";
    if (res?.file_deleted) msg += "，原图已删除";
    ElMessage.success(msg);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

// ---------------------------------------------------------------------------
// 处理「未识别版式」通知
// ---------------------------------------------------------------------------
// ⚠ 2026-11-30：原来跳 `/ocr-rules`（识别特征管理），该页面已随 1.0 清理删除。
//   2.0 不再产生「未识别版式」通知，这条路径只面对库里遗留的老通知。
//   现在改成「关掉弹窗并标记为忽略」—— 历史数据没有规则要改，
//   忽略就是正确处理。函数名保留 `goRules` 避免模板多处改动。
function goRules() {
  reviewVisible.value = false;
  // 「未识别版式」通知：当前没有规则要处理，忽略即可
  return ignoreRow(current.value, true);
}
</script>

<style scoped>
.wrap { display: flex; flex-direction: column; gap: 12px; }
.panel-head h2 { font-size: 16px; font-weight: 600; margin: 0 0 4px; }
.panel-head .sub { color: var(--dim, #8b99a8); font-size: 12.5px; margin: 0; }

.stat-row { display: flex; gap: 10px; flex-wrap: wrap; }
.stat {
  background: var(--card, #151c24); border: 1px solid var(--line, #1e2833);
  border-radius: 8px; padding: 8px 16px; min-width: 108px;
  display: flex; flex-direction: column; gap: 2px;
}
.stat .k { font-size: 11.5px; color: var(--dim, #8b99a8); }
.stat .v { font-size: 19px; font-weight: 600; font-variant-numeric: tabular-nums; }
.stat.err .v { color: #ef4444; }
.stat.warn .v { color: #f59e0b; }

.filter-bar {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  background: var(--card, #151c24); border: 1px solid var(--line, #1e2833);
  border-radius: 8px; padding: 9px 11px;
}
.filter-bar .count { color: var(--dim, #8b99a8); font-size: 12px; }
.filter-bar .upload-btn { margin-left: auto; }

.table-scroll { border-radius: 8px; overflow: hidden; }

.tag {
  display: inline-block; font-size: 11.5px; padding: 1px 7px; border-radius: 4px;
}
.tag.c { background: #10283a; color: #7dd3fc; }
.tag.o { background: #1c2530; color: #9aa9b8; }
.tag.f { background: #2a1f10; color: #fbbf24; }

/*
 * 「异常原因」标签配色 —— 按**严重等级**统一（用户 2026-11-18）。
 *
 * 用户指出：「未识别版式 没有背景颜色，和上面 3 个原因显示风格不统一，
 *            我建议你按严重等级统一加上背景颜色。」
 *
 * 原来 `.pill.gray` 的底色 `#1c2530` 与表格行底几乎同色，看起来像没上色。
 * 现在三种等级都有**明确可见**的底色 + 描边，且不再有 gray 这个"隐形"档：
 *   error   → 红   （入库失败类）
 *   warning → 琥珀 （绝大多数异常）
 *   info    → 蓝   （提示类）
 */
.pill {
  display: inline-block;
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 10px;
  border: 1px solid transparent;
  line-height: 1.5;
  /* ⚠ 必须 nowrap：列宽算得略窄时，中文会被逐字换行成竖条
     （实测「APP月报」被挤成「APP 月/报」两行）。 */
  white-space: nowrap;
}
.pill.amber { background: #3a2a10; color: #fcd34d; border-color: #92400e; }
.pill.red   { background: #3b1417; color: #fca5a5; border-color: #991b1b; }
.pill.blue  { background: #0f2740; color: #7dd3fc; border-color: #1d4ed8; }

/* 「类型」列的标签同理（APP月报 / 充电订单），不许竖排 */
.tag {
  white-space: nowrap;
}

/* 类别标签后的补充说明（如「2026-06」），用户 2026-11-18 要求显示具体月份 */
.cause-detail {
  margin-left: 6px;
  font-size: 11.5px;
  color: var(--el-text-color-regular, #cfd3dc);
  word-break: break-all;
}

/* 疑似重复：与哪条明细重复 + 跳转链接（用户 2026-11-18） */
.dup-list {
  margin-top: 3px;
  font-size: 11.5px;
  line-height: 1.5;
  word-break: break-all;
}
.dup-label { color: var(--el-text-color-secondary, #8b99a8); }
.dup-link {
  margin: 0 2px;
  color: var(--el-color-primary, #409eff);
  text-decoration: underline;
  text-underline-offset: 2px;
  font-weight: 600;
  cursor: pointer;
}
.dup-link:hover { color: var(--el-color-primary-light-3, #79bbff); }

/* 「通知详情」列（用户 2026-11-18 由「文件名」列改造而来） */
.detail-cell {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0 8px;
  line-height: 1.6;
  max-height: 42px;          /* 最多两行，超出省略 */
  overflow: hidden;
}
.detail-title {
  font-weight: 600;
  color: var(--el-text-color-primary, #e5eaf3);
}
.detail-file {
  font-size: 11.5px;
  color: var(--el-text-color-secondary, #8b99a8);
  word-break: break-all;
}

/* 识别时间可点（用户 2026-11-18：点击打开通知详情弹窗） */
.time-link {
  cursor: pointer;
  color: var(--el-color-primary, #409eff);
  text-decoration: underline;
  text-underline-offset: 2px;
}
.time-link:hover { color: var(--el-color-primary-light-3, #79bbff); }

/* 详情弹窗里的重复明细行 */
.dup-detail-row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  padding: 2px 0;
}
/* ⚠ 必须 nowrap：不加的话 flex 子项会被压到最窄，
     实测「充电记录 #1」被逐字竖排成「充/电/记/录/#1」。 */
.dup-detail-row :deep(.dup-link),
.dup-detail-row .dup-link {
  flex: none;
  white-space: nowrap;
}
.dup-detail-row .dup-meta {
  flex: 1 1 auto;
  min-width: 0;
}
.dup-meta {
  font-size: 11.5px;
  color: var(--el-text-color-secondary, #8b99a8);
}

/* 操作列按钮间距（用户 2026-11-18：「4 个按钮间隔缩短到一个字宽度」）。
   字号 12px 时一个汉字宽 ≈ 12px，所以 gap 用 12px。 */
.cell-actions {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: nowrap;
}
/* el-button link 自带左右 padding（约 4px）+ `.el-button + .el-button` 的
   margin-left: 12px，两者叠加会把"一字间距"撑成两三字宽 —— 全部压到 0，
   让实际视觉间距就等于 gap（一字宽）。 */
.cell-actions :deep(.el-button) {
  padding-left: 0;
  padding-right: 0;
  margin-left: 0;
}
.cell-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

/* ---------- 弹窗内部 ---------- */
.box {
  background: var(--card, #151c24); border: 1px solid var(--line, #1e2833);
  border-radius: 8px; margin-bottom: 11px; overflow: hidden;
}
.box-h {
  padding: 7px 11px; border-bottom: 1px solid var(--line, #1e2833);
  font-size: 12px; font-weight: 600; background: var(--card2, #1a222c);
  display: flex; align-items: center;
}
/* 原图标题：整体一行不换行，「原始图片（文件名）」格式，文件名超长省略 */
.box-h.img-title {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 1.5;
}
.box-h.img-title .fname {
  color: var(--dim, #8b99a8);
  font-weight: 400;
  font-size: 11px;
}
.box-h .right { margin-left: auto; font-weight: 400; font-size: 11px; color: var(--dim, #8b99a8); }
.box-b { padding: 9px 11px; }

.errbox {
  background: #2a1215; border: 1px solid #7f1d1d; border-radius: 7px;
  padding: 10px 12px; color: #fca5a5; font-size: 12.5px;
}
.errbox .et { font-weight: 600; color: #f87171; margin-bottom: 5px; }
.errbox .msg { white-space: pre-wrap; line-height: 1.6; }

.rawtext {
  background: #0d1319; border: 1px solid var(--line, #1e2833); border-radius: 6px;
  padding: 9px 11px; font-family: Consolas, Monaco, monospace; font-size: 11.5px;
  line-height: 1.7; color: #a8bccd; max-height: 130px; overflow-y: auto;
  white-space: pre-wrap; word-break: break-all;
}

/* 左图右表单：固定高度保证底部齐平 */
.split {
  display: flex; gap: 12px; align-items: stretch; height: 620px; margin-bottom: 0;
}
.col-img { width: 380px; flex: none; display: flex; }
.col-info { flex: 1; min-width: 0; display: flex; }

/*
 * 三栏布局（用户 2026-11-18 重新设计处理弹窗）
 * --------------------------------------------
 *   左：图片（宽度收窄到能看清的合理尺寸，不占过多空间）
 *   中：异常订单（可编辑，竖向排列）
 *   右：原始充电订单（只读，竖向排列）
 *
 * 宽度分配：图片 300px（原 380 太占地方）、右侧 320px（数据栏要放标签+值）、
 * 中间吃掉剩余 —— 中间是唯一可编辑区，最需要空间。
 */
.split3 {
  display: flex;
  gap: 12px;
  align-items: stretch;
  height: 620px;
}
.col-img3 { width: 300px; flex: none; display: flex; }
.col-mid { flex: 1 1 auto; min-width: 0; display: flex; }
.col-right { width: 320px; flex: none; display: flex; }

/* 中间表单：竖向单列（原来是两列的 form-grid） */
.form-col {
  display: flex;
  flex-direction: column;
  gap: 0;
}

/*
 * 两栏逐行对齐（用户 2026-11-18）—— 第 3 版实现
 * ---------------------------------------------
 * 前两版失败的根因：用 `el-form-item` 渲染中间栏。
 *   el-form-item 内部有 label padding(2px) + content 高度 + margin，
 *   即使外面套了固定高度的 .align-row，内部元素仍会撑破，
 *   实测逐行累积偏差 6~7px（17→24→31→…→66）。
 *
 * 本版做法：**两栏使用完全相同的 DOM 结构与完全相同的 CSS**——
 *   label（18px 行高）+ 值（28px 高）
 * 中间用 `<label>` + el-input，右侧用 `<span>` × 2，
 * 行高都用 `height: var(--align-row-h)` 钉死，不再依赖任何第三方组件的内部盒模型。
 */
:root,
.review-dialog {
  --align-row-h: 50px;
}

/* 两栏共用的行骨架
   ⚠ border 会占 1px 高度：右侧有 dashed 下边框、中间没有 → 每行差 1px、累积偏移。
     所以两侧都加同一条透明边框，配合 box-sizing: border-box 让高度真正相等。 */
.align-row,
.exist-row {
  height: var(--align-row-h);
  display: flex;
  flex-direction: column;
  justify-content: flex-start;
  overflow: hidden;
  box-sizing: border-box;
  border-bottom: 1px dashed transparent;   /* 占位，与右侧视觉边框同时长 */
  padding: 0;
}
.align-row { padding: 0 2px; }
.exist-row { padding: 0 6px; border-bottom-color: var(--line, #1e2833); }
.exist-row:last-of-type { border-bottom-color: transparent; }

/* 两栏共用的 label */
.align-label,
.exist-label {
  display: block;
  height: 18px;
  line-height: 18px;
  font-size: 12px;
  font-weight: 600;
  color: var(--dim, #8b99a8);
  margin: 0;
  flex: none;
}

/* 两栏共用的「值」高度 */
.align-input,
.exist-value {
  height: 28px;
  line-height: 26px;
  box-sizing: border-box;
  flex: none;
}

/* 中间栏：el-input 撑满宽度，压掉默认高度 */
.align-row .align-input {
  width: 100%;
}
.align-row :deep(.el-input__wrapper) {
  height: 28px;
  padding: 0 8px;
}
.align-row :deep(.el-input__inner) {
  height: 26px;
  line-height: 26px;
  font-size: 13px;
}
.align-row :deep(.el-input-number) {
  width: 100%;
  height: 28px;
  line-height: 26px;
}

/* 处理备注（不参与对齐，单独一行） */
.note-row { margin-top: 6px; }
.note-row .align-label { margin-bottom: 2px; }

/* 右侧只读栏 */
.exist-box { display: flex; flex-direction: column; width: 100%; margin-bottom: 0; }
.exist-scroll { flex: 1; overflow-y: auto; min-height: 0; padding-right: 4px; }

/* 中间表单容器：与右侧 .exist-scroll 一样从同样的起点开始 */
.form-col { display: flex; flex-direction: column; gap: 0; }
.exist-value {
  font-size: 13px;
  word-break: break-all;
  color: var(--el-text-color-primary, #e5eaf3);
  padding: 0 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.exist-empty { color: var(--el-text-color-placeholder, #6b7683); }
/* 中间栏没有对应字段（实付/单价/备注）：斜体弱化，避免误以为能左右比对 */
.exist-row.is-extra .exist-label { font-style: italic; }
.exist-row.is-extra .exist-value { font-style: italic; }

/* 与「识别值」不一致 → 高亮，提醒人工重点核对 */
.exist-row.is-diff { background: rgba(250, 204, 21, .10); border-radius: 4px; }
.exist-row.is-diff .exist-value { color: #fcd34d; font-weight: 600; }
.exist-hint {
  margin: 8px 6px 2px;
  font-size: 11px;
  line-height: 1.6;
  color: var(--dim, #8b99a8);
}
.diff-hint { color: #fcd34d; }
.dash-hint { font-style: italic; }
.img-box, .form-box { display: flex; flex-direction: column; width: 100%; margin-bottom: 0; }
.img-area { flex: 1; display: flex; padding: 7px; min-height: 0; }
.form-area { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.form-scroll { flex: 1; overflow-y: auto; min-height: 0; padding-right: 4px; }

.imgwrap {
  position: relative; flex: 1; display: flex; align-items: center; justify-content: center;
  background: #0d1319; border: 1px solid var(--line, #1e2833); border-radius: 6px;
  overflow: hidden; cursor: zoom-in;
}
.imgwrap img { max-width: 100%; max-height: 100%; object-fit: contain; }
.zoom-hint {
  position: absolute; right: 8px; bottom: 8px; font-size: 11px;
  background: rgba(0,0,0,.55); color: #cbd5e1; padding: 2px 7px; border-radius: 4px;
}
.no-img {
  flex: 1; display: flex; align-items: center; justify-content: center;
  color: var(--dim, #8b99a8); font-size: 12px; text-align: center; padding: 20px;
  border: 1px dashed var(--line, #2b3541); border-radius: 6px;
}
.no-img-title { font-size: 13px; color: var(--text, #cdd9e5); margin-bottom: 6px; }
.no-img-hint { font-size: 11.5px; line-height: 1.6; color: var(--dim, #6b7a89); }

/* 原图找不到：红色虚线框 + 醒目标题（用户 2026-11-18） */
.no-img-failed {
  border-color: rgba(248, 113, 113, 0.45);
  background: rgba(248, 113, 113, 0.05);
}
.no-img-failed .no-img-title {
  color: #fca5a5;
  font-weight: 600;
}
.no-img-failed .missing-file {
  display: inline-block;
  font-family: Consolas, Monaco, monospace;
  font-size: 11px;
  background: rgba(0, 0, 0, 0.3);
  padding: 1px 6px;
  border-radius: 4px;
  color: #f87171;
  word-break: break-all;
  margin: 3px 0 5px;
}
.no-file { color: var(--dim, #6b7a89); font-size: 11.5px; }

.no-form { padding: 6px 2px; }
.no-form-text { font-size: 12.5px; line-height: 1.75; color: var(--sub, #a8bccd); margin-bottom: 8px; }
.no-form-text b { color: var(--accent, #38bdf8); }
.drop {
  flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 8px; color: var(--dim, #8b99a8); font-size: 12px; cursor: pointer;
  border: 1px dashed var(--line, #2b3541); border-radius: 6px;
}
.drop .big { font-size: 30px; opacity: .5; }
/* 全屏查看器的触发器：本身不占空间（图片只在 el-image-viewer 里显示） */
.preview-trigger {
  position: fixed;
  left: -9999px;
  top: -9999px;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 4px 14px; }
.form-grid :deep(.el-form-item) { margin-bottom: 10px; }
.form-grid :deep(.el-form-item__label) { padding-bottom: 2px; font-size: 11.5px; color: var(--dim, #8b99a8); }
.form-grid :deep(.need-fill .el-input__wrapper),
.form-grid :deep(.need-fill .el-textarea__inner) {
  box-shadow: 0 0 0 1px #b91c1c inset;
}
.ocr-src { font-size: 10.5px; color: var(--dim, #6b7a89); margin-top: 2px; line-height: 1.3; }
.ocr-src .v { color: #f59e0b; font-family: Consolas, monospace; }
.ocr-src .v.warn { color: #6b7a89; }
.req { color: #f87171; }

.btnrow {
  display: flex; align-items: center; gap: 9px;
  margin-top: auto; padding-top: 11px;
  border-top: 1px solid var(--line, #1e2833);
}
.btnrow .grow { flex: 1; }
</style>
