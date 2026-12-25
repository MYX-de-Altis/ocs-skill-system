import java.io.*;
import java.awt.Point;
import java.util.*;
import java.nio.file.*;
import java.lang.reflect.*;
import javax.swing.KeyStroke;
import java.nio.charset.StandardCharsets;

// Compile with the system JDK 8, then run with the Java bundled with VASSAL.
public class NativeTurn extends VerifyGame {
    Object module, gs, tracker;
    PrintWriter out;
    Map<String,Object> aliases = new HashMap<>();
    Map<String,Object> maps = new HashMap<>();
    Map<String,Point> snapped = new HashMap<>();
    static void check(boolean ok, String why) {
        if (!ok) throw new IllegalArgumentException(why);
    }
    static String enc(String s) {
        return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }
    void report(String kind, String... values) {
        out.print(kind);
        for (String v:values) out.print("\t"+enc(v));
        out.println();
        out.flush();
    }
    Collection<?> components(String name) throws Exception {
        return (Collection<?>)call(module,"getAllDescendantComponentsOf",cls(name));
    }
    Object piece(String id) throws Exception {
        Object p=aliases.containsKey(id)?aliases.get(id):call(gs,"getPieceForId",id);
        check(p!=null && call(p,"getMap")!=null && !cls("counters.Stack").isInstance(p),"unknown counter "+id);
        return p;
    }
    void record(Object cmd) throws Exception {
        check(cmd!=null,"action returned no command");
        String s=(String)call(module,"encode",cmd);
        check(s!=null && !s.isEmpty() && !s.equals("null"),"empty native command");
        report("COMMAND",s);
    }
    void move(Object p, Object map, Point pt, boolean snap) throws Exception {
        check(map!=null,"unknown map");
        String key=call(map,"getMapName")+" "+pt;
        if (snap) {
            pt=(Point)call(map,"snapTo",pt);
            snapped.put(key,new Point(pt));
        } else if(snapped.containsKey(key)) {
            // A preceding move created this stack. Its native center may
            // differ from the printed-grid estimate by a few pixels.
            pt=new Point(snapped.get(key));
        }
        check(call(map,"findBoard",pt)!=null,"destination outside board "+pt);
        record(call(map,"placeOrMerge",p,pt));
        check(call(p,"getMap")==map && pt.equals(call(p,"getPosition")),"move failed");
        report("POSITION",call(p,"getId").toString(),call(map,"getMapName").toString(),""+pt.x,""+pt.y);
    }
    void menu(Object p,String name) throws Exception {
        String key=(String)cls("counters.Properties").getField("KEY_COMMANDS").get(null);
        Object[] all=(Object[])call(p,"getProperty",key);
        KeyStroke stroke=null;
        for(Object kc:all) {
            String label=(String)call(kc,"getName");
            if(label==null || !(Boolean)call(kc,"isEnabled")) continue;
            KeyStroke k=(KeyStroke)call(kc,"getKeyStroke");
            if(k==null) continue;
            if(name.isEmpty()) report("MENU",call(p,"getId").toString(),label,k.toString());
            if(name.equals(label)){
                check(stroke==null || stroke.equals(k),"ambiguous command "+name);
                stroke=k;
            }
        }
        if(name.isEmpty()) return;
        check(stroke!=null,"command unavailable "+name);
        Set<Object> before=Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>());
        before.addAll((Collection<?>)call(gs,"getAllPieces"));
        record(call(p,"keyEvent",stroke));
        // PlaceMarker assigns ParentID after it has captured AddPiece.
        // Preserve that link in the replay as a separate reversible change.
        for(Object child:(Collection<?>)call(gs,"getAllPieces")){
            if(before.contains(child) || cls("counters.Stack").isInstance(child)) continue;
            Object parent=call(child,"getProperty","ParentID");
            if(parent==null || parent.toString().isEmpty()) continue;
            Method set=cls("property.PersistentPropertyContainer").getMethod("setPersistentProperty",Object.class,Object.class);
            String current=(String)call(child,"getState");
            set.invoke(child,"ParentID",null);
            check(!current.equals(call(child,"getState")),"missing serialized parent link");
            Object link=cls("command.ChangeTracker").getConstructor(cls("counters.GamePiece")).newInstance(child);
            set.invoke(child,"ParentID",parent);
            check(current.equals(call(child,"getState")),"parent link restore failed");
            record(call(link,"getChangeCommand"));
        }
    }
    void apply(String[] a) throws Exception {
        String op=a[0];
        if(op.equals("step")) { report("STEP",a[1]); return; }
        if(op.equals("phase")) {
            String prev=(String)call(tracker,"getState");
            check(prev.startsWith("0|"+a[1]+";"),"unexpected tracker "+prev);
            String next="0|"+a[2]+prev.substring(prev.indexOf(';'));
            Object cmd=call(tracker,"decode","TURN"+call(tracker,"getId")+"\t"+next);
            call(cmd,"execute"); record(cmd);
            check(next.equals(call(tracker,"getState")),"tracker update failed");
            report("PHASE",a[2]); return;
        }
        if(op.equals("global")) {
            Object found=null;
            for(Object c:components("build.module.GlobalKeyCommand")){
                if(a[1].equals(call(c,"getConfigureName"))) {
                    check(found==null,"ambiguous global"); found=c;
                }
            }
            check(found!=null,"unknown global "+a[1]);
            call(module,"pauseLogging");
            call(found,"apply");
            Object cmd=call(module,"resumeLogging");
            if(cmd!=null) {
                String raw=(String)call(module,"encode",cmd);
                if(raw!=null && !raw.replace("\\","").replace("\u001b","").trim().isEmpty())
                    report("COMMAND",raw);
            }
            report("GLOBAL",a[1]);
            return;
        }
        if(op.equals("place")) {
            Object slot=null;
            for(Object v:components("build.widget.PieceSlot"))
                if(a[2].equals(call(v,"getGpId"))) {slot=v;break;}
            check(slot!=null,"unknown marker "+a[2]);
            Object p=call(call(cls("counters.PieceCloner"),"getInstance"),"clonePiece",call(slot,"getPiece"));
            move(p,maps.get(a[3]),new Point(Integer.parseInt(a[4]),Integer.parseInt(a[5])),Boolean.parseBoolean(a[6]));
            aliases.put(a[1],p);
            report("ALIAS",a[1],call(p,"getId").toString());
            return;
        }
        Object p=piece(a[1]);
        if(op.equals("menu")) menu(p,a[2]);
        else if(op.equals("move")) move(p,maps.get(a[2]),new Point(Integer.parseInt(a[3]),Integer.parseInt(a[4])),Boolean.parseBoolean(a[5]));
        else if(op.equals("remove")) {
            Object cmd=cls("command.RemovePiece").getConstructor(cls("counters.GamePiece")).newInstance(p);
            call(cmd,"execute");record(cmd);
            check(call(gs,"getPieceForId",a[1])==null,"removal failed");
        }
        else if(op.equals("set")) {
            String[] fields=((String)call(p,"getState")).split("\t",-1);
            int ix=fields.length+Integer.parseInt(a[2]);
            check(ix>=0 && ix<fields.length-1 && fields[ix].replace("\\","").equals(a[3]),"unexpected field "+a[1]+" "+a[2]+" "+fields[ix]);
            Object change=cls("command.ChangeTracker").getConstructor(cls("counters.GamePiece")).newInstance(p);
            fields[ix]=a[4]+fields[ix].substring(a[3].length());
            call(p,"setState",String.join("\t",fields));
            record(call(change,"getChangeCommand"));
            check(((String)call(p,"getState")).split("\t",-1)[ix].equals(fields[ix]),"state rejected");
        }
        else throw new IllegalArgumentException(op);
    }
    void start(String[] args) throws Exception {
        Constructor<?> c=cls("launch.Player$PlayerMenuManager").getDeclaredConstructor();
        c.setAccessible(true);c.newInstance();
        Object archive=cls("tools.DataArchive").getConstructor(String.class).newInstance(args[0]);
        module=cls("launch.BasicModule").getConstructor(archive.getClass()).newInstance(archive);
        call(cls("build.GameModule"),"init",module);
        gs=call(module,"getGameState");
        call(call(gs,"decodeSavedGame",new File(args[1])),"execute");
        java.awt.EventQueue.invokeAndWait(()->{});
        tracker=components("build.module.turn.TurnTracker").iterator().next();
        for(Object map:(Collection<?>)call(cls("build.module.Map"),"getMapList"))
            maps.put((String)call(map,"getMapName"),map);
        out=new PrintWriter("response","UTF-8");
        if(args.length==2) {
            Object logger=call(module,"getLogger");
            Field f=logger.getClass().getDeclaredField("logInput"); f.setAccessible(true);
            int n=0;
            if((Boolean)call(logger,"hasMoreCommands")){
                for(Object cmd:(List<?>)f.get(logger)){
                    call(cmd,"execute");
                    java.awt.EventQueue.invokeAndWait(()->{});
                    report("REPLAY",""+(++n),(String)call(tracker,"getState"));
                }
            }
            PrintWriter wr=new PrintWriter("states","UTF-8");
            for(Object p:(Collection<?>)call(gs,"getAllPieces")){
                Object parent=call(p,"getParent");
                wr.println(call(p,"getId")+" "+(parent==null?"root":call(parent,"getId"))+" "+call(p,"getPosition")+" "+enc((String)call(p,"getState")));
            }
            wr.close();
        } else {
            check(!(Boolean)call(call(module,"getLogger"),"hasMoreCommands"),"expected VSAV");
            for(String line:Files.readAllLines(Paths.get(args[2]),StandardCharsets.UTF_8)){
                String[] a=line.split("\t",-1);
                try {apply(a);} catch(Exception e){throw new Exception("failed: "+line,e);}
            }
            if(args.length>3) {
                String save=(String)call(module,"encode",call(gs,"getRestoreCommand"));
                Files.write(Paths.get("end.txt"),save.getBytes(StandardCharsets.UTF_8));
            }
        }
        report("TRACKER",(String)call(tracker,"getState"));
        out.close();
    }
    public static void main(String[] args) {
        NativeTurn worker = new NativeTurn();
        try {worker.start(args);System.exit(0);}
        catch(Throwable e){
            e.printStackTrace();
            // Once the engine is ready, a rejected order or bad save is a task
            // failure. Reflection may wrap a fatal JVM/linkage error.
            for(Throwable cause=e; cause!=null; cause=cause.getCause()) {
                if(cause instanceof VirtualMachineError || cause instanceof LinkageError)
                    System.exit(1);
            }
            if(worker.gs!=null && e instanceof Exception) {
                System.err.println("OCS_TASK_ERROR");
                System.exit(65);
            }
            System.exit(1);
        }
    }
}
