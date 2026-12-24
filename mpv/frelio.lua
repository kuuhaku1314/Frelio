local mp = require("mp")
local msg = require("mp.msg")
local utils = require("mp.utils")

local script = debug.getinfo(1, "S").source:sub(2)
local folder = utils.split_path(script)
local root = utils.join_path(folder, "..")
local app = utils.join_path(root, "Frelio.exe")
local data = utils.join_path(root, "data")
local userdata = utils.join_path(root, "userdata")
local pid = mp.get_property_number("pid")
local session_tag = string.format("%d-%d", pid, math.floor(mp.get_time() * 1000000))
local status_path = utils.join_path(data, "mpv-direct/" .. pid .. ".json")
local attached = {}
local active = false
local signature
local config_signature
local generation = 0
local request
local settle
local current_token
local current_error
local pending_order

local function read_file(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local content = file:read("*a")
    file:close()
    return content
end

local function config_key()
    return (read_file(utils.join_path(userdata, "rules.json")) or "") ..
        "\0" .. (read_file(utils.join_path(userdata, "settings.json")) or "")
end

local function matches_label(filter, label)
    local name = label == "frelio_depth8" and "lavfi" or "animejanai"
    return filter.label == label and filter.name == name
end

local function owns(filter)
    for _, label in ipairs(attached) do
        if matches_label(filter, label) then return true end
    end
    return false
end

local function attachment_issue()
    if #attached == 0 then return end
    local next_label = 1
    for _, filter in ipairs(mp.get_property_native("vf", {})) do
        if matches_label(filter, attached[next_label]) then
            if filter.enabled == false then return "mpv 已停用 Frelio 滤镜" end
            next_label = next_label + 1
            if next_label > #attached then return end
        end
    end
    return "mpv 未按流程顺序挂载全部 Frelio 滤镜"
end

local function native_order_issue()
    if not pending_order then return end
    local actual = {}
    for _, path in ipairs(pending_order.stats_files) do
        local log = read_file(path)
        if not log then return end
        local step = ""
        for line in (log .. "\n"):gmatch("([^\n]*)\n") do
            if line:match("^%s*native kernels: %S") then
                local code = step:match("RIFE v(%d+) Interpolation ")
                local name = step:match("Applied Model: (.+); +New Video Resolution:")
                    or step:match("Applied Temporal Model: (.+) %(%d+ frames")
                if code then name = "RIFE v" .. code end
                if name then actual[#actual + 1] = name end
            end
            step = line
        end
    end
    local models = {}
    for _, stage in ipairs(pending_order.stages) do
        if stage.kind == "rife" then
            models[#models + 1] = "RIFE v" .. stage.code
        elseif stage.kind ~= "depth8" then
            models[#models + 1] = stage.model:gsub("%.onnx$", "")
        end
    end
    if #actual < #models then return end
    pending_order = nil
    if #actual ~= #models then return "mpv 原生滤镜报告的模型数量与配置不符" end
    for i, model in ipairs(models) do
        if actual[i] ~= model then
            return "mpv 原生滤镜报告的模型顺序与配置不符"
        end
    end
end

local function install_filters(plan)
    local labels = plan.labels
    for _, filter in ipairs(mp.get_property_native("vf", {})) do
        for _, label in ipairs(labels) do
            if filter.label == label then return "mpv 滤镜标签已被占用 @" .. label end
        end
    end
    attached = labels
    if not mp.commandv("vf", "add", plan.filter) then
        return "无法加载 Frelio 滤镜，请检查播放器构建和渲染配置"
    end
    local issue = attachment_issue()
    if not issue and #plan.stages > 1 then pending_order = plan end
    return issue
end

local function decoded_format(params)
    local hw = params["hw-pixelformat"]
    if hw and hw ~= "" then return hw end
    return params.pixelformat or ""
end

local function publish()
    if not current_token then return end
    local file = io.open(status_path, "wb")
    if not file then return end
    local error_message = current_error or attachment_issue()
    local source = mp.get_property_native("video-dec-params", {})
    file:write(utils.format_json({
        token = current_token,
        error = error_message,
        bypassed = error_message ~= nil and #attached == 0,
        input = {width = source.w, height = source.h, fps = mp.get_property_number("container-fps", 0),
                 format = decoded_format(source)},
        output_format = decoded_format(mp.get_property_native("video-out-params", {})),
        refresh = mp.get_property_number("display-fps", 60),
        frame_drops = mp.get_property_number("frame-drop-count"),
        avsync = mp.get_property_number("avsync"),
    }))
    file:close()
end

local function remove_filters()
    pending_order = nil
    local filters = mp.get_property_native("vf", {})
    for i = #filters, 1, -1 do
        local filter = filters[i]
        if owns(filter) and not mp.commandv("vf", "remove", "@" .. filter.label) then return false end
    end
    attached = {}
    return true
end

local function release_session(token)
    if not token then return end
    local session = utils.join_path(data, "mpv-direct/" .. token)
    for _, kind in ipairs({"onnx", "rife"}) do
        local directory = utils.join_path(session, kind)
        for _, model in ipairs(utils.readdir(directory, "files") or {}) do
            os.remove(utils.join_path(directory, model))
        end
    end
    -- Lua cannot remove directories on Windows. The next plan reaps this session.
    local marker = io.open(utils.join_path(session, "released"), "wb")
    if marker then marker:close() end
end

local function finish_plan()
    if not remove_filters() then return false end
    release_session(current_token)
    current_token = nil
    return true
end

local function cancel_request()
    generation = generation + 1
    if request then
        mp.abort_async_command(request)
        request = nil
    end
end

local function warn(text)
    msg.warn(text)
    mp.osd_message("Frelio · " .. text, 3)
end

local function update()
    local params = mp.get_property_native("video-dec-params")
    if not active or not params or not params.w or not params.h then return end

    local fps = mp.get_property_number("container-fps", 0)
    local refresh = mp.get_property_number("display-fps", 60)
    if refresh <= 0 then refresh = 60 end
    local format = decoded_format(params)
    local hardware = params["hw-pixelformat"] and format ~= params.pixelformat and params.pixelformat or ""
    local key = string.format("%dx%d/%.4f/%.2f/%s/%s", params.w, params.h, fps, refresh, hardware, format)
    if key == signature then return end
    signature = key
    cancel_request()

    for _, filter in ipairs(mp.get_property_native("vf", {})) do
        if filter.name == "animejanai" and not owns(filter) and filter.enabled ~= false then
            finish_plan()
            os.remove(status_path)
            warn("已启用另一条 AnimeJaNai 滤镜")
            return
        end
    end

    local current = generation
    local token = session_tag .. "-" .. current
    local result_path = utils.join_path(data, "mpv-direct/" .. token .. "/plan.json")
    request = mp.command_native_async({
        name = "subprocess",
        args = {app, "--mpv-plan", token, tostring(params.w), tostring(params.h), tostring(fps), tostring(refresh), format, hardware},
        playback_only = true,
    }, function(success, result)
        if current ~= generation or not active then
            release_session(token)
            return
        end
        request = nil
        local plan
        if not success or not result or result.status ~= 0 then
            plan = {error = "无法生成播放计划，请检查 Frelio.exe 的位置"}
        else
            local content = read_file(result_path)
            plan = (content and utils.parse_json(content)) or {error = "无法读取播放计划"}
        end
        if not finish_plan() then
            release_session(token)
            current_error = "无法移除上一流程的滤镜"
            warn(current_error)
            publish()
            return
        end
        current_token = token
        current_error = plan.error
        if not current_error and plan.filter then
            current_error = install_filters(plan)
            if current_error then remove_filters() end
        end
        if current_error then
            warn(current_error)
        else
            msg.info("流程 " .. plan.profile .. " · " .. plan.reason)
            for _, path in ipairs(plan.stats_files) do
                msg.info("原生滤镜状态 " .. path)
            end
        end
        publish()
    end)
end

local function schedule()
    if not active then return end
    if settle then settle:kill() end
    settle = mp.add_timeout(0.15, update)
end

local function reset()
    active = false
    signature = nil
    os.remove(status_path)
    if settle then settle:kill() end
    cancel_request()
    finish_plan()
end

mp.register_event("file-loaded", function()
    active = true
    config_signature = config_key()
    schedule()
end)
mp.register_event("end-file", reset)
mp.register_event("shutdown", reset)
mp.observe_property("video-dec-params", "native", schedule)
mp.observe_property("container-fps", "number", schedule)
mp.observe_property("display-fps", "number", schedule)
mp.add_periodic_timer(1, function()
    if not active then return end
    local key = config_key()
    if key ~= config_signature then
        config_signature = key
        signature = nil
        schedule()
    end
    local order_issue = native_order_issue()
    if order_issue then
        current_error = order_issue .. (remove_filters() and "，已原画直通" or "，无法卸载滤镜")
        warn(current_error)
    end
    publish()
end)
