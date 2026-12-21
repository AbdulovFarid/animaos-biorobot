-- Run only in an isolated test world with anima_bridge_autostart=false.
assert(core.settings:get_bool("anima_bridge_autostart") == false)
-- Only the isolated test config trusts this driver to emulate the host mailbox.
local test_env = assert(core.request_insecure_environment())
local events = {}
local log = core.log
core.log = function(level, text)
    if type(text) == "string" and text:find("[anima_event] ", 1, true) then
        local payload = text:match("%[anima_event%] (.*)")
        local event = core.parse_json(payload)
        if event then events[event.kind] = event.data end
    end
    return log(level, text)
end
local cmd = core.registered_chatcommands
local runtime = core.get_modpath("anima_bridge") .. "/runtime"
local serial = 0
local function send(action, options, callback)
    serial = serial + 1
    local id = "qa-command-" .. serial
    local data = {action=action,source="human",player="qa-player",
        request_id="qa-build",command_id=id}
    for key, value in pairs(options or {}) do data[key] = value end
    local handle = assert(test_env.io.open(runtime .. "/command.json", "w"))
    handle:write(core.write_json(data))
    handle:close()
    core.after(0.6, function()
        local ack = events.planner_command
        assert(ack and ack.command_id == id and ack.success,
            "command was not acknowledged: " .. action .. " / " .. core.serialize(ack))
        if callback then callback(ack) end
    end)
end

core.after(0, function()
    core.load_area({x=-16,y=0,z=-16},{x=16,y=16,z=16})
    for x=-1,0 do for z=-1,0 do core.forceload_block({x=x*16,y=0,z=z*16},true) end end
    core.set_timeofday(0.5)
    -- A flat field and several reachable trunks; never alter a real player's world.
    for x=-12,12 do for z=-12,12 do
        core.set_node({x=x,y=2,z=z},{name="rp_default:dirt"})
        for y=3,12 do core.set_node({x=x,y=y,z=z},{name="air"}) end
    end end
    for _,x in ipairs({-7,7}) do for _,z in ipairs({-4,4}) do
        for y=3,10 do core.set_node({x=x,y=y,z=z},{name="rp_default:tree"}) end
    end end
    local get_player = core.get_player_by_name
    core.get_player_by_name = function(name)
        if name == "qa-player" then return {get_pos=function() return {x=0,y=2.5,z=0} end} end
        return get_player(name)
    end
    assert(cmd.anima_spawn.func("qa-player"))
    send("socialize",{target={x=7,y=3,z=0}},function()
        send("build",{},function()
            assert(events.build_started and events.build_started.human_request_id=="qa-build")
            local function wait_for_material()
                local _,status=cmd.anima_build.func("qa-player","status")
                local boards=tonumber(status:match("доски: (%d+)"))
                if boards == 0 then core.after(0.5,wait_for_material); return end
                send("rest",{},function()
                    local _,paused=cmd.anima_build.func("qa-player","status")
                    local kept=tonumber(paused:match("доски: (%d+)"))
                    assert(kept>=boards-2 and paused:find("выключено",1,true), "pause lost the inventory")
                    send("status",{},function(ack)
                        assert(ack.result:find("строительство=",1,true), "body status was overwritten")
                        send("build",{resume=true},function()
                            local function wait_for_house()
                                local done=events.build_completed
                                if not done then core.after(0.5,wait_for_house); return end
                                assert(done.human_request_id=="qa-build")
                                for _,k in ipairs({"support","interior","doorway","roof","walls","access"}) do
                                    assert(done.quality[k],"invalid house: "..k)
                                end
                                send("socialize",{target={x=7,y=3,z=0}},function()
                                    send("stop",{},function()
                                        local _,status=cmd.anima_build.func("qa-player","status")
                                        assert(status:find("выключено",1,true))
                                        log("action","[anima_command_check] PASS: follow -> build -> rest -> resume -> verified house -> stop")
                                        core.request_shutdown("Human command integration passed",false,0)
                                    end)
                                end)
                            end
                            wait_for_house()
                        end)
                    end)
                end)
            end
            wait_for_material()
        end)
    end)
end)
core.after(55,function() error("Human command integration timed out") end)
