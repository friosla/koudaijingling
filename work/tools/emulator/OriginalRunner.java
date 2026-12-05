import java.awt.image.BufferedImage;
import java.io.File;
import java.net.SocketPermission;
import java.nio.file.Path;
import java.security.Permission;
import java.util.Arrays;
import javax.imageio.ImageIO;
import javax.microedition.lcdui.*;
import org.microemu.device.ui.CommandUI;
import org.microemu.DisplayAccess;
import org.microemu.MIDletBridge;
import org.microemu.app.Headless;
import org.microemu.app.Main;
import org.microemu.app.ui.noui.NoUiDisplayComponent;
import org.microemu.device.InputMethod;
import org.microemu.device.impl.DeviceImpl;
import org.microemu.device.j2se.J2SEDevice;
import org.microemu.device.j2se.J2SEInputMethod;
import org.microemu.device.j2se.J2SEMutableImage;

/** Hosts MicroEmulator. Captures its framebuffer and sends only ordinary key events. */
@SuppressWarnings("removal")
public class OriginalRunner {
    /** Maps keypad 2/4/5/6/8 game actions while preserving all raw MIDP keyCodes. */
    public static class KdjlInputMethod extends J2SEInputMethod {
        @Override
        public int getGameAction(int keyCode) {
            switch (keyCode) {
                case Canvas.KEY_NUM2: return Canvas.UP;
                case Canvas.KEY_NUM8: return Canvas.DOWN;
                case Canvas.KEY_NUM4: return Canvas.LEFT;
                case Canvas.KEY_NUM6: return Canvas.RIGHT;
                case Canvas.KEY_NUM5: return Canvas.FIRE;
                default: return super.getGameAction(keyCode);
            }
        }
    }

    /** Custom MicroEmulator device descriptor class used in both gui and capture modes. */
    public static class KdjlDevice extends J2SEDevice {
        private final InputMethod inputMethod = new KdjlInputMethod();

        @Override
        public InputMethod getInputMethod() {
            return inputMethod;
        }
    }
    private static class LocalNetwork extends SecurityManager {
        @Override public void checkConnect(String host, int port) {
            if (!"127.0.0.1".equals(host)) {
                System.err.println("Blocked before DNS/connect: " + host + " port " + port);
                throw new SecurityException("Only 127.0.0.1 is allowed");
            }
        }
        @Override public void checkConnect(String host, int port, Object context) { checkConnect(host,port); }
        @Override public void checkPermission(Permission p) {
            if (p instanceof SocketPermission) {
                String name=p.getName();
                int colon=name.indexOf(':');
                checkConnect(colon<0 ? name : name.substring(0,colon), -1);
            }
            if (p instanceof RuntimePermission && "setSecurityManager".equals(p.getName()))
                throw new SecurityException("Network guard already installed");
        }
    }
    private static DisplayAccess snapshot(File directory, int step, String label) throws Exception {
        var display=MIDletBridge.getMIDletAccess().getDisplayAccess();
        var screen=(NoUiDisplayComponent)DeviceImpl.getEmulatorContext().getDisplayComponent();
        BufferedImage frame=(BufferedImage)((J2SEMutableImage)screen.getDisplayImage()).getImage();
        if (!MIDletBridge.getCurrentMIDlet().getClass().getName().equals("Heart") ||
                frame.getWidth()!=240 || frame.getHeight()!=320) throw new IllegalStateException("Wrong MIDlet or resolution");
        File output=new File(directory,String.format("%03d-%s.png",step,label));
        ImageIO.write(frame,"png",output);
        System.out.printf("frame %s | Heart | %s | %dx%d%n",output.getName(),
                display.getCurrent().getClass().getName(),frame.getWidth(),frame.getHeight());
        return display;
    }
    private static void enterText(Displayable current, int index, String value) {
        if (current instanceof TextBox && index==0) {
            ((TextBox)current).setString(value);
        } else if (current instanceof Form) {
            Form form=(Form)current;
            int found=0;
            for (int i=0;i<form.size();i++) {
                if (form.get(i) instanceof TextField && found++==index) {
                    ((TextField)form.get(i)).setString(value);
                    return;
                }
            }
            throw new IllegalStateException("No editable field with this index");
        } else throw new IllegalStateException("Expected a native text editor");
    }
    private static void command(DisplayAccess display,String label) {
        for(Object ui:display.getCurrentUI().getCommandsUI()) {
            Command cmd=((CommandUI)ui).getCommand();
            if(cmd.getLabel().equals(label)) {
                display.commandAction(cmd,display.getCurrent());
                return;
            }
        }
        throw new IllegalStateException("Command absent on current screen: "+label);
    }
    public static void main(String[] args) {
        try {
            System.setSecurityManager(new LocalNetwork());
            String[] emulatorArgs={"--rms","file","--resizableDevice","240","320","--device","kdjl/device.xml",Path.of(args[1]).toAbsolutePath().toString()};
            if ("gui".equals(args[0])) { Main.main(emulatorArgs); return; }
            File directory=new File(args[2]);
            if (!directory.isDirectory()) throw new IllegalArgumentException("Missing screenshot directory");
            new Thread(()->Headless.main(emulatorArgs),"MicroEmulator").start();
            long deadline=System.nanoTime()+30_000_000_000L;
            while (MIDletBridge.getMIDletAccess()==null
                    || MIDletBridge.getMIDletAccess().getDisplayAccess()==null
                    || MIDletBridge.getMIDletAccess().getDisplayAccess().getCurrent()==null) {
                if (System.nanoTime()>=deadline) throw new IllegalStateException("Heart display was not ready in 30 seconds");
                Thread.sleep(100);
            }
            Thread.sleep(1200);
            int step=0;
            DisplayAccess display=snapshot(directory,step++,"startup");
            for (String action : Arrays.copyOfRange(args,3,args.length)) {
                String label=action.replace('=','-');
                if (action.startsWith("text=")) {
                    enterText(display.getCurrent(),0,action.substring(5));label="text";
                    Thread.sleep(150);
                } else if (action.startsWith("field") && action.contains("=")) {
                    int split=action.indexOf('=');
                    enterText(display.getCurrent(),Integer.parseInt(action.substring(5,split)),action.substring(split+1));
                    label="field";Thread.sleep(150);
                } else if (action.startsWith("command=")) {
                    command(display,action.substring(8));label="command";Thread.sleep(950);
                } else if (action.startsWith("wait=")) Thread.sleep(Integer.parseInt(action.substring(5)));
                else {
                    int key=Integer.parseInt(action);
                    display.keyPressed(key);Thread.sleep(110);display.keyReleased(key);
                    Thread.sleep(950);
                }
                display=snapshot(directory,step++,label);
            }
            System.exit(0);
        } catch (Throwable t) {t.printStackTrace();System.exit(1);}
    }
}
