import java.nio.file.*;
import jdk.internal.org.objectweb.asm.*;

/** Rewrites existing transport calls. Other instructions and line numbers retain their order. */
public class Redirect implements Opcodes {
    public static void main(String[] args) throws Exception {
        for (String file:args) {
            Path path=Path.of(file);
            ClassReader reader=new ClassReader(Files.readAllBytes(path));
            ClassWriter writer=new ClassWriter(0);
            reader.accept(new ClassVisitor(ASM8,writer) {
                @Override public MethodVisitor visitMethod(int a,String name,String desc,String sig,String[] exceptions) {
                    return new MethodVisitor(ASM8,super.visitMethod(a,name,desc,sig,exceptions)) {
                        @Override public void visitMethodInsn(int op,String owner,String n,String d,boolean itf) {
                            if (op==INVOKESTATIC && owner.equals("javax/microedition/io/Connector") && n.equals("open")) {
                                super.visitMethodInsn(INVOKESTATIC,"LocalTransport",n,d,false);
                            } else if (op==INVOKEINTERFACE && owner.equals("javax/microedition/io/HttpConnection") && n.equals("setRequestProperty")) {
                                super.visitMethodInsn(INVOKESTATIC,"LocalTransport",n,"(Ljavax/microedition/io/HttpConnection;Ljava/lang/String;Ljava/lang/String;)V",false);
                            } else if (op==INVOKEVIRTUAL && n.equals("platformRequest") && d.equals("(Ljava/lang/String;)Z")) {
                                super.visitInsn(POP2);super.visitInsn(ICONST_0);
                            } else super.visitMethodInsn(op,owner,n,d,itf);
                        }
                        @Override public void visitLdcInsn(Object c) {
                            if (c instanceof String) {
                                String s=(String)c;
                                if (s.startsWith("http://") && s.length()>7) {
                                    int slash=s.indexOf('/',7);
                                    s="http://127.0.0.1:15926"+(slash<0 ? "/" : s.substring(slash));
                                }
                                c=s.replace("10.0.0.172:80","127.0.0.1:15926");
                            }
                            super.visitLdcInsn(c);
                        }
                    };
                }
            },0);
            Files.write(path,writer.toByteArray());
        }
    }
}
