// Load a BT XML with the real BehaviorTree.CPP 4, using stand-in nodes built
// from a node list, and report whether the factory accepts the tree.
//
//   btcpp_check --models nodes.txt [--lib lib.xml]... --xml tree.xml --tree MainTree [--tick]
//
// nodes.txt: one node per line, "<Action|Condition> <ID> [i:port|o:port|b:port]..."
#include <behaviortree_cpp/bt_factory.h>

#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace
{
class StubAction : public BT::SyncActionNode
{
public:
  StubAction(const std::string & name, const BT::NodeConfig & cfg) : BT::SyncActionNode(name, cfg) {}
  BT::NodeStatus tick() override { return BT::NodeStatus::SUCCESS; }
};

class StubCondition : public BT::ConditionNode
{
public:
  StubCondition(const std::string & name, const BT::NodeConfig & cfg) : BT::ConditionNode(name, cfg) {}
  BT::NodeStatus tick() override { return BT::NodeStatus::SUCCESS; }
};

int registerStubs(BT::BehaviorTreeFactory & factory, const std::string & path)
{
  std::ifstream in(path);
  if (!in) {
    throw std::runtime_error("cannot open " + path);
  }
  int count = 0;
  std::string line;
  while (std::getline(in, line)) {
    std::istringstream ss(line);
    std::string kind, id, tok;
    if (!(ss >> kind >> id)) {
      continue;
    }
    BT::TreeNodeManifest m;
    m.registration_ID = id;
    m.type = kind == "Condition" ? BT::NodeType::CONDITION : BT::NodeType::ACTION;
    while (ss >> tok) {
      const std::string name = tok.substr(2);
      if (tok.rfind("o:", 0) == 0) {
        m.ports.insert(BT::OutputPort(name));
      } else if (tok.rfind("b:", 0) == 0) {
        m.ports.insert(BT::BidirectionalPort(name));
      } else {
        m.ports.insert(BT::InputPort(name));
      }
    }
    if (m.type == BT::NodeType::CONDITION) {
      factory.registerBuilder(m, BT::CreateBuilder<StubCondition>());
    } else {
      factory.registerBuilder(m, BT::CreateBuilder<StubAction>());
    }
    ++count;
  }
  return count;
}
}  // namespace

int main(int argc, char ** argv)
{
  std::string models, xml, tree_id;
  std::vector<std::string> libs;
  bool tick = false;
  for (int i = 1; i < argc; ++i) {
    const std::string a = argv[i];
    auto next = [&]() -> std::string {
      if (i + 1 >= argc) {
        throw std::runtime_error("missing value after " + a);
      }
      return argv[++i];
    };
    if (a == "--models") {
      models = next();
    } else if (a == "--lib") {
      libs.push_back(next());
    } else if (a == "--xml") {
      xml = next();
    } else if (a == "--tree") {
      tree_id = next();
    } else if (a == "--tick") {
      tick = true;
    } else {
      std::cerr << "unknown argument " << a << "\n";
      return 2;
    }
  }
  if (xml.empty() || tree_id.empty()) {
    std::cerr << "usage: btcpp_check --models nodes.txt [--lib lib.xml]... --xml tree.xml --tree ID [--tick]\n";
    return 2;
  }
  try {
    BT::BehaviorTreeFactory factory;
    int n = models.empty() ? 0 : registerStubs(factory, models);
    for (const auto & l : libs) {
      factory.registerBehaviorTreeFromFile(l);
    }
    factory.registerBehaviorTreeFromFile(xml);
    auto tree = factory.createTree(tree_id);
    std::size_t nodes = 0;
    tree.applyVisitor([&](BT::TreeNode *) { ++nodes; });
    std::cout << "OK: " << tree_id << " created, " << nodes << " nodes, " << n << " stub types\n";
    if (tick) {
      auto status = tree.tickWhileRunning();
      std::cout << "TICK: " << BT::toStr(status) << "\n";
    }
  } catch (const std::exception & e) {
    std::cout << "FAIL: " << e.what() << "\n";
    return 1;
  }
  return 0;
}
