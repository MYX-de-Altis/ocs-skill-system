import java.io.*;
import java.util.*;
import java.lang.reflect.*;
public class VerifyGame {
 static Class<?> cls(String s)throws Exception {return Class.forName("VASSAL."+s);}
 static Object call(Object a,String s,Object...v)throws Exception{
  Class<?> c=a instanceof Class?(Class<?>)a:a.getClass();
  Method m=null;
  for(Method me:c.getMethods()) if(me.getName().equals(s)&&me.getParameterCount()==v.length){
   boolean ok=true;int k=0;
   for(Class<?> b:me.getParameterTypes())if(!b.isInstance(v[k++]))ok=false;
   if(ok){m=me;break;}
  }
  if(m==null)throw new Exception("method "+s+" on "+c);
  return m.invoke(a instanceof Class?null:a,v);
 }
 static void run(String[] args)throws Exception{
   Constructor<?> menu=cls("launch.Player$PlayerMenuManager").getDeclaredConstructor(); menu.setAccessible(true);menu.newInstance();
   Object ar=cls("tools.DataArchive").getConstructor(String.class).newInstance(new File(args[0]).getAbsolutePath());
   Class<?> gm=cls("build.GameModule");
   Object module=cls("launch.BasicModule").getConstructor(ar.getClass()).newInstance(ar);
   call(gm,"init",module);
   Object gs=call(module,"getGameState");
   System.out.println("Module initialized");
   Object load=call(gs,"decodeSavedGame",new File(args[1]));
   System.out.println("Decoded "+call(load,"getClass"));
   call(load,"execute"); java.awt.EventQueue.invokeAndWait(()->{});
   Object logger=call(module,"getLogger");
   System.out.println("Loaded "+((Collection)call(gs,"getAllPieces")).size()+" replay="+call(logger,"hasMoreCommands"));
   int i=0;
   if((Boolean)call(logger,"hasMoreCommands")){
     Field f=logger.getClass().getDeclaredField("logInput"); f.setAccessible(true);
     for(Object cmd:(List)f.get(logger)){
       call(cmd,"execute"); java.awt.EventQueue.invokeAndWait(()->{});System.out.println("step "+(++i)+" nodes="+(((Object[])call(cmd,"getSubCommands")).length+1)+" pieces="+((Collection)call(gs,"getAllPieces")).size());
     }
   }
   PrintWriter wr=new PrintWriter(new File(args[1]).getName()+".state","UTF-8");
   Method id=cls("counters.GamePiece").getMethod("getId"), par=cls("counters.GamePiece").getMethod("getParent"),st=cls("counters.GamePiece").getMethod("getState"),pos=cls("counters.GamePiece").getMethod("getPosition");
   for(Object piece:(Collection)call(gs,"getAllPieces")){
     Object parent=par.invoke(piece);
     wr.println(id.invoke(piece)+" "+(parent==null?"root":id.invoke(parent))+" "+pos.invoke(piece)+" "+Base64.getEncoder().encodeToString(st.invoke(piece).toString().getBytes("UTF-8")));
   }
   wr.close();   for(int k=2;k<args.length;k++){
     Object piece=call(gs,"getPieceForId",args[k]);if(piece==null){System.out.println("missing "+args[k]);continue;}
     String state=(String)call(piece,"getState");
     System.out.println(args[k]+" "+call(piece,"getPosition")+" "+state.substring(Math.max(0,state.length()-115)).replace("\\",""));
   }
 }
 public static void main(String[] args){
   try{run(args);System.out.println("VERIFIED");System.exit(0);}catch(Throwable t){t.printStackTrace();System.exit(1);}
 }
}



