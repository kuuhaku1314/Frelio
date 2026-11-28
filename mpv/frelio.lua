local mp = require("mp")
local msg = require("mp.msg")
local utils = require("mp.utils")

local script = debug.getinfo(1, "S").source:sub(2)
local folder = utils.split_path(script)
local root = utils.join_path(folder, "..")
local app = utils.join_path(root, "Frelio.exe")
local data = utils.join_path(root, "data")
local pid = mp.get_property_number("pid")
local session_tag = string.format("%d-%d", pid, math.floor(mp.get_time() * 1000000))
local status_path = utils.join_path(data, "mpv-direct/" .. pid .. ".json")
local label = "frelio_aji"
local active = false
local signature
local config_signature
local generation = 0
local request
local settle
local current_token
local current_error
local has_filter = false

local function read_file(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local content = file:read("*a")
    file:close()
    return content
end

local function config_key()
    return (read_file(utils.join_path(data, "rules.json")) or "") ..
        "\0" .. (read_file(utils.join_path(data, "settings.json")) or "")
end

local function own_filter()
    for _, filter in ipairs(mp.get_property_native("vf", {})) do
        if filter.label == label then return filter end
    end
end

local function publish()
    if not current_token then return end
    local file = io.open(status_path, "wb")
    if not file then return end
    local filter = has_filter and own_filter()
    local error_message = current_error
    if has_filter and (not filter or filter.enabled == false) then
        error_message = "mpv 已停用 Frelio 滤镜"
    end
    local source = mp.get_property_native("video-dec-params", {})
    file:write(utils.format_json({
        token = current_token,
        error = error_message,
        input = {width = source.w, height = source.h, fps = mp.get_property_number("container-fps", 0)},
        refresh = mp.get_property_number("display-fps", 60),
        frame_drops = mp.get_property_number("frame-drop-count"),
        avsync = mp.get_property_number("avsync"),
    }))
    file:close()
end

local function remove_filter()
    if own_filter() and not mp.commandv("vf", "remove", "@" .. label) then return end
    has_filter = false
    if not current_token then return end
    local session = utils.join_path(data, "mpv-direct/" .. current_token)
    for _, kind in ipairs({"onnx", "rife"}) do
        local directory = utils.join_path(session, kind)
        for _, model in ipairs(utils.readdir(directory, "files") or {}) do
            os.remove(utils.join_path(directory, model))
        end
    end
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
    local key = string.format("%dx%d/%.4f/%.2f", params.w, params.h, fps, refresh)
    if key == signature then return end
    signature = key
    cancel_request()

    for _, filter in ipairs(mp.get_property_native("vf", {})) do
        if filter.name == "animejanai" and filter.label ~= label and filter.enabled ~= false then
            remove_filter()
            current_token = nil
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
        args = {app, "--mpv-plan", token, tostring(params.w), tostring(params.h), tostring(fps), tostring(refresh)},
        playback_only = true,
    }, function(success, result)
        if current ~= generation or not active then return end
        request = nil
        if not success or not result or result.status ~= 0 then
            warn("无法生成播放计划，请检查 Frelio.exe 的位置")
            return
        end
        local content = read_file(result_path)
        local plan = content and utils.parse_json(content)
        if not plan then
            warn("无法读取播放计划")
            return
        end
        remove_filter()
        current_token = token
        current_error = plan.error
        if not current_error and plan.filter then
            has_filter = mp.commandv("vf", "add", plan.filter) == true
            if not has_filter then
                current_error = "无法加载 AnimeJaNai，请检查播放器构建和渲染配置"
            end
        end
        if current_error then
            warn(current_error)
        else
            msg.info("流程 " .. plan.profile .. " · " .. plan.reason)
            if plan.stats then msg.info("原生滤镜状态 " .. plan.stats) end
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
    remove_filter()
    current_token = nil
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
    publish()
end)
