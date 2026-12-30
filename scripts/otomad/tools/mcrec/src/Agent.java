import java.lang.classfile.*;
import java.lang.classfile.instruction.*;
import java.lang.constant.*;
import java.lang.instrument.*;
import java.security.ProtectionDomain;

// Minecraft 26.x（難読化なし）に、毎コマの呼び出しと「窓を出さない」を差し込む。
public class Agent {
	static final ClassDesc REC = ClassDesc.of("McRec");
	public static void premain(String args, Instrumentation inst) {
		inst.addTransformer(new ClassFileTransformer() {
			@Override
			public byte[] transform(ClassLoader l, String name, Class<?> c, ProtectionDomain d, byte[] b) {
				try {
					if ("net/minecraft/client/Minecraft".equals(name)) return minecraft(b);
					if ("com/mojang/blaze3d/platform/Window".equals(name)) return window(b);
				} catch (Throwable t) { t.printStackTrace(); }
				return null;
			}
		});
	}
	static ClassFile cf() {
		return ClassFile.of(ClassFile.ClassHierarchyResolverOption.of(ClassHierarchyResolver.ofResourceParsing(ClassLoader.getSystemClassLoader()).orElse(ClassHierarchyResolver.defaultResolver())));
	}
	static byte[] minecraft(byte[] b) {
		CodeTransform ct = new CodeTransform() {
			@Override public void atStart(CodeBuilder cb) { cb.invokestatic(REC, "before", MethodTypeDesc.ofDescriptor("()V")); }
			@Override public void accept(CodeBuilder cb, CodeElement e) {
				if (e instanceof ReturnInstruction) cb.invokestatic(REC, "after", MethodTypeDesc.ofDescriptor("()V"));
				cb.with(e);
			}
		};
		ClassFile cf = cf();
		return cf.transformClass(cf.parse(b), ClassTransform.transformingMethodBodies(m -> m.methodName().equalsString("renderFrame"), ct));
	}
	static byte[] window(byte[] b) {
		CodeTransform ct = (cb, e) -> {
			if (e instanceof InvokeInstruction i && i.name().equalsString("glfwCreateWindow")) cb.invokestatic(REC, "createWindow", i.typeSymbol());
			else cb.with(e);
		};
		ClassFile cf = cf();
		return cf.transformClass(cf.parse(b), ClassTransform.transformingMethodBodies(ct));
	}
}
