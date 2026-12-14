import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const IFACE = '<node><interface name="org.tuiplatform.Dock"><method name="Attach"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/></method><method name="Visible"><arg type="b" direction="in"/></method><method name="Detach"/><method name="Status"><arg type="s" direction="out"/></method></interface></node>';
export default class Dock extends Extension {
    enable() {
        this.visible = false;
        this.bus = Gio.DBusExportedObject.wrapJSObject(IFACE,this);
        this.bus.export(Gio.DBus.session,'/org/tuiplatform/Dock');
        this.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT,50,()=> {
            try { this.sync(); } catch(e) { this.status='Dock error: '+e.message; console.error(e); }
            return GLib.SOURCE_CONTINUE;
        });
    }
    Attach(host, ide, x,y,w,h) {
        if(this.hostToken!==host || this.ideToken!==ide) { if(this.ide && this.ideToken!==ide) this.ide.minimize(); this.hostId=null; this.ideId=null; }
        this.hostToken=host; this.ideToken=ide; this.rect=[x,y,w,h]; this.visible=true; this.sync();
    }
    Status() { return this.status || 'Waiting for attachment'; }
    Visible(value) { this.visible=value; }
    Detach() { if(this.ide) this.ide.unminimize(); this.hostToken=null; this.ideToken=null; this.ide=null; }
    sync() {
        if(!this.hostToken) return;
        const windows=global.get_window_actors().map(a=>a.meta_window);
        const host=windows.find(w=>w.get_stable_sequence()===this.hostId) || windows.find(w=>(w.get_title()||'').includes(this.hostToken)) || windows.find(w=>String(w.get_pid())===this.hostToken );
        const ide=windows.find(w=>w.get_stable_sequence()===this.ideId) || windows.find(w=>this.ideToken.startsWith('app:') ? [w.get_wm_class(),w.get_wm_class_instance()].some(v=>(v||'').toLowerCase()===this.ideToken.slice(4).toLowerCase()) : (w.get_title()||'').includes(this.ideToken));
        if(!ide) { this.status='IDE window not found'; return; }
        this.ide=ide; this.ideId=ide.get_stable_sequence();
        if(!host) { this.status='Kitty host not found'; return; }
        this.hostId=host.get_stable_sequence();
        if(host.minimized || !this.visible || host.get_workspace()!==global.workspace_manager.get_active_workspace()) {
            this.status='Dock hidden';
            if(!ide.minimized) ide.minimize();
            return;
        }
        this.status='Dock attached: host '+this.hostId+' IDE '+this.ideId;
        if(ide.minimized) ide.unminimize();
        if(ide.is_fullscreen()) ide.unmake_fullscreen();
        if(ide.get_maximized()) ide.unmaximize(3);
        if(ide.get_workspace()!==host.get_workspace()) ide.change_workspace(host.get_workspace());
        const r=host.get_buffer_rect();
        const frame=host.get_frame_rect();
        const [x,y,w,h]=this.rect;
        const left=Math.max(frame.x,r.x+Math.round(r.width*x/1000));
        const top=Math.max(frame.y,r.y+Math.round(r.height*y/1000));
        const right=Math.min(frame.x+frame.width,r.x+Math.round(r.width*(x+w)/1000));
        const bottom=Math.min(frame.y+frame.height,r.y+Math.round(r.height*(y+h)/1000));
        const target=[left,top,Math.max(1,right-left),Math.max(1,bottom-top)];
        const a=ide.get_frame_rect();
        if(a.x!==target[0]||a.y!==target[1]||a.width!==target[2]||a.height!==target[3]) ide.move_resize_frame(true,...target);
        if(global.display.focus_window===host) ide.raise();
        if(a.width>target[2]+2 || a.height>target[3]+2) this.status='Dock resizing: application may enforce minimum dimensions';
        this.status='Dock attached: host '+this.hostId+' IDE '+this.ideId+' target '+target.join(',')+' actual '+[a.x,a.y,a.width,a.height].join(',');
    }
    disable() {
        if(this.timer) GLib.source_remove(this.timer);
        this.Detach();
        this.bus?.unexport();
        this.bus=null;
    }
}
